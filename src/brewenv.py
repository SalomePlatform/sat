#!/usr/bin/env python
#-*- coding:utf-8 -*-
#  Copyright (C) 2010-2026  CEA, EDF
#
#  This library is free software; you can redistribute it and/or
#  modify it under the terms of the GNU Lesser General Public
#  License as published by the Free Software Foundation; either
#  version 2.1 of the License.
#
#  This library is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
#  Lesser General Public License for more details.
#
#  You should have received a copy of the GNU Lesser General Public
#  License along with this library; if not, write to the Free Software
#  Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA  02111-1307 USA

"""
macOS: isolated Homebrew environment of an application (APPLICATION.brew_env).

When /opt/homebrew/bin is in PATH, the whole Homebrew installation is visible
to the build: CMake searches the prefix of every <prefix>/bin directory of
PATH (and always /usr/local), the Homebrew pkgconf has
/opt/homebrew/lib/pkgconfig compiled in, and the Homebrew aclocal reads
/opt/homebrew/share/aclocal (dirlist). A Python, Qt, Boost, HDF5... installed
with brew for another purpose can then be used instead of the product built by
sat.

With brew_env : 'yes' in the application, sat creates, like a Python venv:

  <workdir>/BREW_ENV/
      bin/            links to the programs of the declared formulae only
                      (gcc: gfortran only; libtool: glibtool, glibtoolize and
                      libtoolize -> glibtoolize, never libtool which is the
                      Apple tool; aclocal: wrapper restricted to share/aclocal)
      include/ lib/   headers and libraries (gmp, mpfr, libmpc...)
      lib/pkgconfig/  .pc files, the only default directory of pkg-config
      share/aclocal/  m4 macros (libtool.m4, pkg.m4...)
      activate        to use the same environment by hand (bash/zsh)
      brew.lock       exposed formulae, versions and Cellar paths

The links point to <brew prefix>/opt/<formula>: the private prefix of each
formula, stable across "brew upgrade" (brew.lock tells which version was
there when the environment was generated: it is regenerated when it changes).

The formulae are the system_info.brew and system_info.brew_dev lists of the
native products of the application (the ones checked by
"sat config <app> --check_system"), plus APPLICATION.brew_env_formulae.

The build environment (sat compile, sat environ: env_build.*) then gets:
  - BREW_ENV/bin in PATH, after the products built by sat,
  - the Homebrew, /usr/local and MacPorts directories removed from the
    inherited PATH-like variables (sat compile only: the env_build files keep
    the PATH of the shell that sources them, "source BREW_ENV/activate" before
    to get the same isolation),
  - BREW_ENV in CMAKE_PREFIX_PATH, after the products built by sat: the
    find_path and find_library commands of CMake only search the
    <prefix>/include and <prefix>/lib of the <prefix>/bin directories of
    PATH on Windows (find_package does it on all platforms),
  - PKG_CONFIG_LIBDIR=BREW_ENV/lib/pkgconfig: the .pc files of the formulae,
    and the ones Homebrew provides for the libraries of macOS (zlib, bzip2,
    expat, libffi, libxml-2.0, sqlite3...: <brew repository>/Library/
    Homebrew/os/mac/pkgconfig/<macOS version>, a default directory of the
    Homebrew pkg-config that PKG_CONFIG_LIBDIR replaces). They describe the
    libraries of the SDK, and the .pc files of the products built by sat
    (PKG_CONFIG_PATH) come first,
  - SAT_BREW_ENV=BREW_ENV (for the compilation scripts),
and the CMake options get CMAKE_IGNORE_PREFIX_PATH (see compilation.py).
"""

import os
import sys
import glob
import shutil
import platform
import subprocess

try:
    from shlex import quote as _sh_quote
except ImportError:  # python 2
    from pipes import quote as _sh_quote

import src

BREW_ENV_DIRNAME = "BREW_ENV"
LOCK_FILENAME = "brew.lock"
ACTIVATE_FILENAME = "activate"

# version of the layout below: a change regenerates the existing environments
LAYOUT_VERSION = "4"

# directories hidden from the build environment, in addition to the prefix
# returned by "brew --prefix": Apple Silicon and Intel Homebrew, MacPorts
HIDDEN_PREFIXES = ("/opt/homebrew", "/usr/local", "/opt/local")

# variables inherited from the shell that are cleaned of HIDDEN_PREFIXES
PATH_LIKE_VARIABLES = ("PATH",
                       "DYLD_LIBRARY_PATH",
                       "DYLD_FALLBACK_LIBRARY_PATH",
                       "LIBRARY_PATH",
                       "CPATH",
                       "C_INCLUDE_PATH",
                       "CPLUS_INCLUDE_PATH",
                       "OBJC_INCLUDE_PATH",
                       "PKG_CONFIG_PATH",
                       "ACLOCAL_PATH",
                       "CMAKE_PREFIX_PATH",
                       "CMAKE_FRAMEWORK_PATH",
                       "CMAKE_APPBUNDLE_PATH")

# files of a formula exposed in BREW_ENV (glob patterns relative to the opt
# prefix of the formula), unless the formula has its own rule
DEFAULT_FILES = ("bin/*",
                 "include/*",
                 "lib/*.dylib",
                 "lib/*.a",
                 "lib/pkgconfig/*.pc",
                 "share/aclocal/*.m4")

# specific rules:
#   files    : replaces DEFAULT_FILES
#   aclocal  : programs replaced by a wrapper that adds
#              --system-acdir=BREW_ENV/share/aclocal (the Homebrew automake
#              writes a dirlist that points to <prefix>/share/aclocal, i.e. the
#              macros of every installed formula)
#   aliases  : extra links of BREW_ENV, to a file of the same directory
FORMULA_RULES = {
    # bin/ also contains gcc-15, g++-15... and include/ the libstdc++ headers:
    # cc/c++ must stay Apple clang, only the Fortran compiler is used
    "gcc": {"files": ("bin/gfortran",)},
    # bin/ has glibtool and glibtoolize only (libexec/gnubin is never used:
    # its libtool would hide /usr/bin/libtool, the Apple static archiver used
    # by CMake and Xcode). libltdl (plugin loading of graphviz) is exposed
    # as a static library only: the products built with it do not depend on
    # the Homebrew installation at run time (find_library would prefer the
    # .dylib)
    "libtool": {"files": ("bin/glibtool",
                          "bin/glibtoolize",
                          "include/ltdl.h",
                          "include/libltdl",
                          "lib/libltdl.a",
                          "share/aclocal/*.m4"),
                "aliases": {"bin/libtoolize": "glibtoolize"}},
    "automake": {"files": ("bin/automake*",),
                 "aclocal": ("bin/aclocal*",)},
    # libpkgconf is not needed by the products
    "pkgconf": {"files": ("bin/pkgconf",
                          "bin/pkg-config",
                          "share/aclocal/*.m4")},
}

# cache of the environments generated by this sat process (one per workdir)
_GENERATED = {}
_BREW_PREFIX = {}
_BREW_REPOSITORY = {}


class BrewEnv(object):
    '''An isolated Homebrew environment (see the module documentation).'''
    def __init__(self, path, brew_prefix, formulae, missing,
                 macos_pc_dir=None):
        self.path = path                # <workdir>/BREW_ENV
        self.brew_prefix = brew_prefix  # /opt/homebrew
        self.formulae = formulae        # [(name, version, cellar path)]
        self.missing = missing          # formulae not installed
        self.macos_pc_dir = macos_pc_dir  # .pc of the macOS libraries

    @property
    def bin_dir(self):
        return os.path.join(self.path, "bin")

    @property
    def pkgconfig_dir(self):
        return os.path.join(self.path, "lib", "pkgconfig")

    @property
    def activate(self):
        return os.path.join(self.path, ACTIVATE_FILENAME)

    def hidden_prefixes(self):
        '''the directories to hide from the build environment'''
        res = []
        for p in (self.brew_prefix,) + HIDDEN_PREFIXES:
            if p and p not in res:
                res.append(p)
        return res

    def cmake_ignore_prefix_path(self):
        '''value of CMAKE_IGNORE_PREFIX_PATH'''
        return ";".join(self.hidden_prefixes())


def is_enabled(config):
    '''True if the application uses an isolated Homebrew environment
    (macOS and APPLICATION.brew_env is 'yes').'''
    return (src.architecture.is_darwin()
            and "APPLICATION" in config
            and "brew_env" in config.APPLICATION
            and config.APPLICATION.brew_env == "yes")


def get_brew_env_dir(config):
    return os.path.join(config.APPLICATION.workdir, BREW_ENV_DIRNAME)


def find_brew():
    '''the brew program: in PATH, else in its default locations
    (/opt/homebrew/bin is often missing from the PATH given to sat).
    None if Homebrew is not installed.'''
    exe = shutil.which("brew") if hasattr(shutil, "which") else None
    if exe:
        return exe
    for prog, locations, _ in src.system.DARWIN_PKG_MANAGERS:
        if prog != "brew":
            continue
        for loc in locations:
            if os.access(loc, os.X_OK):
                return loc
    return None


def _brew_env_vars():
    env = dict(os.environ)
    env["HOMEBREW_NO_AUTO_UPDATE"] = "1"
    env["HOMEBREW_NO_ENV_HINTS"] = "1"
    env["HOMEBREW_NO_ANALYTICS"] = "1"
    return env


def get_brew_prefix(brew):
    '''the Homebrew prefix ("brew --prefix"): /opt/homebrew, /usr/local...'''
    if brew not in _BREW_PREFIX:
        p = subprocess.Popen([brew, "--prefix"],
                             stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE,
                             env=_brew_env_vars())
        out, err = p.communicate()
        prefix = out.decode("utf-8", "ignore").strip()
        if p.returncode != 0 or not os.path.isdir(prefix):
            raise src.SatException(
                "brew_env: \"%s --prefix\" failed: %s" %
                (brew, err.decode("utf-8", "ignore").strip()))
        _BREW_PREFIX[brew] = prefix
    return _BREW_PREFIX[brew]


def get_brew_repository(brew):
    '''the Homebrew repository ("brew --repository"): /opt/homebrew,
    /usr/local/Homebrew... None if it fails.'''
    if brew not in _BREW_REPOSITORY:
        p = subprocess.Popen([brew, "--repository"],
                             stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE,
                             env=_brew_env_vars())
        out, _err = p.communicate()
        repo = out.decode("utf-8", "ignore").strip()
        _BREW_REPOSITORY[brew] = repo if p.returncode == 0 and \
                                         os.path.isdir(repo) else None
    return _BREW_REPOSITORY[brew]


def _macos_major():
    '''"27" for macOS 27.1 ("" if unknown)'''
    return platform.mac_ver()[0].split(".")[0]


def get_macos_pc_dir(brew, logger):
    '''directory of the .pc files that Homebrew provides for the libraries
    of macOS (zlib.pc, bzip2.pc...): <repository>/Library/Homebrew/os/mac/
    pkgconfig/<macOS major version>, or, for a macOS version newer than the
    Homebrew installation, the most recent one. None if not found.'''
    repo = get_brew_repository(brew)
    if repo is None:
        return None
    base = os.path.join(repo, "Library", "Homebrew", "os", "mac", "pkgconfig")
    if not os.path.isdir(base):
        return None
    major = _macos_major()
    if major and os.path.isdir(os.path.join(base, major)):
        return os.path.join(base, major)
    versions = []
    for d in os.listdir(base):
        try:
            versions.append((int(d), d))
        except ValueError:   # 11.0, 11.1
            continue
    if not versions:
        return None
    best = max(versions)[1]
    logger.warning("brew_env: no .pc files of Homebrew for macOS %s, "
                   "the ones of macOS %s are used (brew update)\n"
                   % (major or "?", best))
    return os.path.join(base, best)


def _system_info_formulae(sysinfo, dist):
    '''brew and brew_dev formulae of a system_info section (and of its
    sub-section for the distribution, same rule as check_system_dep).'''
    res = []
    infos = [sysinfo]
    for key in sysinfo:
        if dist in key and isinstance(sysinfo[key], src.pyconf.Mapping):
            infos.append(sysinfo[key])
    for info in infos:
        for k in ("brew", "brew_dev"):
            if k in info:
                res.extend(str(f) for f in info[k])
    return res


def get_formulae(config):
    '''the Homebrew formulae of the application, in a stable order: the
    brew/brew_dev system_info of its native products, then
    APPLICATION.brew_env_formulae.'''
    formulae = []
    for product in sorted(config.APPLICATION.products):
        pi = src.product.get_product_config(config, product)
        if pi is None or not src.product.product_is_native(pi):
            continue
        if "system_info" in pi:
            formulae += _system_info_formulae(pi.system_info, config.VARS.dist)
    if "brew_env_formulae" in config.APPLICATION:
        formulae += [str(f) for f in config.APPLICATION.brew_env_formulae]
    res = []
    for f in formulae:
        # a tap formula (user/tap/name) has its opt prefix under its name
        name = f.split("/")[-1]
        if name and name not in res:
            res.append(name)
    return res


def _resolve_formulae(brew_prefix, names):
    '''[(name, version, cellar path)] of the installed formulae, and the list
    of the missing ones. opt/<name> -> ../Cellar/<name>/<version>'''
    found = []
    missing = []
    for name in names:
        opt = os.path.join(brew_prefix, "opt", name)
        if not os.path.isdir(opt):
            missing.append(name)
            continue
        cellar = os.path.realpath(opt)
        found.append((name, os.path.basename(cellar), cellar))
    return found, missing


def _lock_content(brew_prefix, formulae, missing, macos_pc_dir=None):
    lines = ["# generated by sat (APPLICATION.brew_env): do not edit",
             "layout %s" % LAYOUT_VERSION,
             "prefix %s" % brew_prefix,
             "macos_pkgconfig %s" % macos_pc_dir]
    for name, version, cellar in formulae:
        lines.append("formula %s %s %s" % (name, version, cellar))
    for name in missing:
        lines.append("missing %s" % name)
    return "\n".join(lines) + "\n"


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except (IOError, OSError):
        return None


def _makedirs(path):
    if not os.path.isdir(path):
        os.makedirs(path)


def _write_executable(path, content):
    with open(path, "w") as f:
        f.write(content)
    os.chmod(path, 0o755)


def _aclocal_wrapper(target, acdir):
    return """#!/bin/sh
# generated by sat (APPLICATION.brew_env)
# aclocal restricted to the m4 macros of the environment: the Homebrew
# aclocal also reads the dirlist of its share/aclocal, i.e. the macros of
# every installed formula (the macros of the products built by sat are found
# with ACLOCAL_PATH, and the ones of automake itself with its own acdir)
exec %s --system-acdir=%s "$@"
""" % (_sh_quote(target), _sh_quote(acdir))


def _populate(tmp_dir, final_dir, brew_prefix, formulae, logger,
              macos_pc_dir=None):
    '''creates the links of the formulae in tmp_dir (renamed final_dir).'''
    for sub in ("bin", "include", os.path.join("lib", "pkgconfig"),
                os.path.join("share", "aclocal")):
        _makedirs(os.path.join(tmp_dir, sub))

    owner = {}  # relative path -> formula, to report the conflicts

    def add(name, rel):
        if rel in owner:
            logger.warning("brew_env: %s of formula %s ignored (already "
                           "provided by %s)\n" % (rel, name, owner[rel]))
            return False
        owner[rel] = name
        _makedirs(os.path.dirname(os.path.join(tmp_dir, rel)))
        return True

    for name, _version, _cellar in formulae:
        opt = os.path.join(brew_prefix, "opt", name)
        rules = FORMULA_RULES.get(name, {})
        nb = 0
        for pattern in rules.get("files", DEFAULT_FILES):
            for path in sorted(glob.glob(os.path.join(opt, pattern))):
                rel = os.path.relpath(path, opt)
                if add(name, rel):
                    # link to opt/<formula>/..., not to the Cellar: stable
                    # across brew upgrade
                    os.symlink(path, os.path.join(tmp_dir, rel))
                    nb += 1
        for pattern in rules.get("aclocal", ()):
            for path in sorted(glob.glob(os.path.join(opt, pattern))):
                rel = os.path.relpath(path, opt)
                if add(name, rel):
                    _write_executable(os.path.join(tmp_dir, rel),
                        _aclocal_wrapper(path, os.path.join(final_dir,
                                                            "share", "aclocal")))
                    nb += 1
        for rel, target in rules.get("aliases", {}).items():
            if not os.path.lexists(os.path.join(tmp_dir, os.path.dirname(rel),
                                                target)):
                continue
            if add(name, rel):
                os.symlink(target, os.path.join(tmp_dir, rel))
                nb += 1
        if nb == 0:
            logger.warning("brew_env: nothing exposed for formula %s (%s)\n"
                           % (name, opt))

    # .pc files of the macOS libraries (zlib, bzip2...), unless a formula
    # provides the same one
    if macos_pc_dir:
        for path in sorted(glob.glob(os.path.join(macos_pc_dir, "*.pc"))):
            rel = os.path.join("lib", "pkgconfig", os.path.basename(path))
            if rel not in owner:
                owner[rel] = "macOS"
                os.symlink(path, os.path.join(tmp_dir, rel))


def _activate_content(benv):
    patterns = []
    for p in benv.hidden_prefixes():
        patterns += [_sh_quote(p), _sh_quote(p) + "/*"]
    return """# generated by sat (APPLICATION.brew_env)
# Isolated Homebrew environment, like a Python venv (bash or zsh):
#     source %(activate)s
#     ...
#     deactivate_brew_env
# Only the formulae listed in %(lock)s are visible: the Homebrew,
# /usr/local and MacPorts directories are removed from PATH and the
# PATH-like variables, pkg-config only searches this environment.

if [ -n "${SAT_BREW_ENV:-}" ] && command -v deactivate_brew_env >/dev/null 2>&1; then
    deactivate_brew_env
fi

_brew_env_clean() {
    # $1 without its empty and hidden directories (portable bash/zsh)
    _brew_env_rest="$1:"
    _brew_env_out=""
    while [ -n "$_brew_env_rest" ]; do
        _brew_env_dir="${_brew_env_rest%%%%:*}"
        _brew_env_rest="${_brew_env_rest#*:}"
        case "$_brew_env_dir" in
            ""|%(patterns)s) ;;
            *) _brew_env_out="${_brew_env_out:+$_brew_env_out:}$_brew_env_dir" ;;
        esac
    done
    printf '%%s' "$_brew_env_out"
}

_BREW_ENV_SAVED=""
for _brew_env_var in %(variables)s PKG_CONFIG_LIBDIR; do
    eval "_brew_env_val=\\${$_brew_env_var+x}\\${$_brew_env_var-}"
    if [ -n "$_brew_env_val" ]; then
        eval "_BREW_ENV_OLD_$_brew_env_var=\\${$_brew_env_var}"
        _BREW_ENV_SAVED="$_BREW_ENV_SAVED $_brew_env_var"
        if [ "$_brew_env_var" != PKG_CONFIG_LIBDIR ]; then
            eval "_brew_env_val=\\$(_brew_env_clean \\"\\${$_brew_env_var}\\")"
            if [ -n "$_brew_env_val" ]; then
                eval "export $_brew_env_var=\\"\\$_brew_env_val\\""
            else
                unset "$_brew_env_var"
            fi
        fi
    fi
done

export SAT_BREW_ENV=%(path)s
export PATH="$SAT_BREW_ENV/bin${PATH:+:$PATH}"
export PKG_CONFIG_LIBDIR="$SAT_BREW_ENV/lib/pkgconfig"
# appended: the products of an env_build.sh sourced afterwards come first
export CMAKE_PREFIX_PATH="${CMAKE_PREFIX_PATH:+$CMAKE_PREFIX_PATH:}$SAT_BREW_ENV"

deactivate_brew_env() {
    for _brew_env_var in %(variables)s PKG_CONFIG_LIBDIR; do
        unset "$_brew_env_var"
    done
    for _brew_env_var in $(printf '%%s' "$_BREW_ENV_SAVED"); do
        eval "export $_brew_env_var=\\"\\$_BREW_ENV_OLD_$_brew_env_var\\""
        unset "_BREW_ENV_OLD_$_brew_env_var"
    done
    unset SAT_BREW_ENV _BREW_ENV_SAVED _brew_env_var _brew_env_val
    unset _brew_env_rest _brew_env_out _brew_env_dir
    unset -f _brew_env_clean deactivate_brew_env
    hash -r 2>/dev/null || true
}
hash -r 2>/dev/null || true
""" % {"activate": _sh_quote(benv.activate),
       "lock": os.path.join(benv.path, LOCK_FILENAME),
       "patterns": "|".join(patterns),
       "variables": " ".join(PATH_LIKE_VARIABLES),
       "path": _sh_quote(benv.path)}


def generate(config, logger, force=False):
    '''Creates (or reuses) the isolated Homebrew environment of the
    application. Returns a BrewEnv, or None if Homebrew is not installed.

    The environment is regenerated when the formulae, their versions or the
    layout change (brew.lock), or with force. It is built in a temporary
    directory, then renamed: a build that runs at the same time keeps a
    complete environment.
    '''
    final_dir = get_brew_env_dir(config)
    if not force and final_dir in _GENERATED:
        return _GENERATED[final_dir]

    brew = find_brew()
    if brew is None:
        logger.warning("brew_env: Homebrew is not installed (brew not found "
                       "in PATH, /opt/homebrew/bin or /usr/local/bin): the "
                       "build environment is not isolated\n")
        _GENERATED[final_dir] = None
        return None

    brew_prefix = get_brew_prefix(brew)
    names = get_formulae(config)
    formulae, missing = _resolve_formulae(brew_prefix, names)
    for name in missing:
        logger.warning("brew_env: formula %s is not installed "
                       "(brew install %s)\n" % (name, name))

    macos_pc_dir = get_macos_pc_dir(brew, logger)
    if macos_pc_dir is None:
        logger.warning("brew_env: .pc files of Homebrew for the macOS "
                       "libraries not found (zlib, bzip2...: pkg-config will "
                       "not find them)\n")
    benv = BrewEnv(final_dir, brew_prefix, formulae, missing, macos_pc_dir)
    lock = _lock_content(brew_prefix, formulae, missing, macos_pc_dir)
    lock_path = os.path.join(final_dir, LOCK_FILENAME)

    if force or _read(lock_path) != lock:
        logger.write("Generating the Homebrew environment %s\n" %
                     src.printcolors.printcLabel(final_dir), 3)
        parent = os.path.dirname(final_dir)
        _makedirs(parent)
        tmp_dir = "%s.tmp%d" % (final_dir, os.getpid())
        if os.path.lexists(tmp_dir):
            shutil.rmtree(tmp_dir)
        try:
            _populate(tmp_dir, final_dir, brew_prefix, formulae, logger,
                      macos_pc_dir)
            with open(os.path.join(tmp_dir, ACTIVATE_FILENAME), "w") as f:
                f.write(_activate_content(benv))
            with open(os.path.join(tmp_dir, LOCK_FILENAME), "w") as f:
                f.write(lock)
            # rmtree removes the links, not what they point to
            if os.path.lexists(final_dir):
                shutil.rmtree(final_dir)
            os.rename(tmp_dir, final_dir)
        finally:
            if os.path.lexists(tmp_dir):
                shutil.rmtree(tmp_dir)
    else:
        logger.write("Homebrew environment %s up to date\n" % final_dir, 5)

    _GENERATED[final_dir] = benv
    return benv


def clean_path_value(value, hidden_prefixes, sep=os.pathsep):
    '''value of a PATH-like variable without its empty entries and the
    entries in hidden_prefixes. Returns (new value, removed entries).'''
    kept = []
    removed = []
    for d in value.split(sep):
        if not d:
            continue
        hidden = False
        for p in hidden_prefixes:
            if d == p or d.startswith(p.rstrip("/") + "/"):
                hidden = True
                break
        if hidden:
            removed.append(d)
        elif d not in kept:
            kept.append(d)
    return sep.join(kept), removed


def set_build_environ(salome_env, logger, in_memory):
    '''Adds the isolated Homebrew environment to a build environment
    (src.environment.SalomeEnviron), at the beginning of
    set_application_env: the products set afterwards come first in PATH.

    :param in_memory bool: True for the environment of the build commands
      (sat compile): the inherited variables are cleaned. False for the
      environment files (env_build.sh): the hidden directories cannot be
      removed from the PATH of the shell that sources them.
    '''
    config = salome_env.cfg
    if (not is_enabled(config) or not salome_env.forBuild
            or salome_env.for_package):
        return
    benv = generate(config, logger)
    if benv is None:
        return

    salome_env.add_line(1)
    salome_env.add_comment("Isolated Homebrew environment (brew_env): %s"
                           % benv.path)

    if in_memory:
        env_dict = salome_env.environ.environ
        for var in PATH_LIKE_VARIABLES:
            if var not in env_dict:
                continue
            value, removed = clean_path_value(env_dict[var],
                                              benv.hidden_prefixes())
            if removed:
                logger.write("  brew_env: removed from %s: %s\n" %
                             (var, " ".join(removed)), 5)
            if value:
                env_dict[var] = value
            else:
                # an empty CPATH or LIBRARY_PATH means the current directory
                del env_dict[var]
    else:
        salome_env.add_comment("For a complete isolation, source "
                               "%s before this file" % benv.activate)

    salome_env.set("SAT_BREW_ENV", benv.path)
    salome_env.prepend("PATH", benv.bin_dir)
    # find_path/find_library (e.g. FindLibLZMA, FindGMP) do not search the
    # include and lib directories of the PATH prefixes on macOS. Prepended
    # here, before the products: they come first in CMAKE_PREFIX_PATH.
    salome_env.prepend("CMAKE_PREFIX_PATH", benv.path)
    salome_env.set("PKG_CONFIG_LIBDIR", benv.pkgconfig_dir)
    salome_env.set("HOMEBREW_NO_AUTO_UPDATE", "1")


def show(config, logger):
    '''(Re)generates the environment and displays its content
    (sat config <application> --brew_env).'''
    if not src.architecture.is_darwin():
        logger.write("brew_env: macOS only\n", 1)
        return 1
    benv = generate(config, logger, force=True)
    if benv is None:
        return 1
    logger.write("\nHomebrew environment of %s\n" %
                 src.printcolors.printcLabel(config.VARS.application), 1)
    logger.write("  directory : %s\n" % benv.path, 1)
    logger.write("  prefix    : %s\n" % benv.brew_prefix, 1)
    for name, version, _cellar in benv.formulae:
        logger.write("  - %-12s %s\n" % (name, version), 1)
    for name in benv.missing:
        logger.write("  - %-12s %s\n" % (name, src.printcolors.printcError(
                                         "not installed")), 1)
    exposed = []
    bin_dir = benv.bin_dir
    if os.path.isdir(bin_dir):
        exposed = sorted(os.listdir(bin_dir))
    logger.write("  programs  : %s\n" % " ".join(exposed), 1)
    if benv.macos_pc_dir:
        logger.write("  macOS .pc : %s\n" % benv.macos_pc_dir, 1)
    logger.write("  by hand   : source %s\n" % benv.activate, 1)
    if not is_enabled(config):
        logger.warning("brew_env is not set to 'yes' in the application: "
                       "sat compile does not use this environment\n")
    if benv.missing:
        logger.write("\nbrew install %s\n" % " ".join(benv.missing), 1)
        return 1
    return 0
