#!/usr/bin/env python
#-*- coding:utf-8 -*-
#  Copyright (C) 2010-2013  CEA/DEN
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

import os
import subprocess
import platform
import re
import sys
import shutil
import glob

import src
import src.brewenv

C_COMPILE_ENV_LIST = ["CC",
                      "CXX",
                      "F77",
                      "CFLAGS",
                      "CXXFLAGS",
                      "LIBS",
                      "LDFLAGS"]

def _sdk_command_output(command):
    '''output of a command, "" if it fails.

    :param command list: the program and its arguments
    '''
    try:
        with open(os.devnull, 'w') as devnull:
            return subprocess.check_output(command, stderr=devnull,
                                           universal_newlines=True).strip()
    except (subprocess.CalledProcessError, OSError):
        return ""


def _find_macos_sdk_path(version):
    '''path of a macOS SDK given by xcrun, "" if it does not exist.

    :param version str: the SDK version ('26.5'), '' for the default SDK
    '''
    path = _sdk_command_output(
        ['xcrun', '--sdk', 'macosx%s' % version, '--show-sdk-path'])
    return path if os.path.isdir(path) else ""


def _available_macos_sdks():
    '''macOS: dictionary {directory: sorted versions} of the SDKs of Xcode and
    of the Command Line Tools known by xcrun. An SDK with several names
    (MacOSX26.sdk -> MacOSX26.5.sdk) is given once, with its full version.
    '''
    developer_dir = _sdk_command_output(['xcode-select', '-p'])
    versions = {}
    for sdks_dir in (os.path.join(developer_dir, "SDKs"),
                     os.path.join(developer_dir, "Platforms",
                                  "MacOSX.platform", "Developer", "SDKs"),
                     "/Library/Developer/CommandLineTools/SDKs"):
        for sdk in glob.glob(os.path.join(sdks_dir, "MacOSX*.sdk")):
            match = re.match(r"MacOSX(\d+(?:\.\d+)*)\.sdk$",
                             os.path.basename(sdk))
            if match and _find_macos_sdk_path(match.group(1)):
                path = os.path.realpath(sdk)
                versions[path] = max(versions.get(path, ""), match.group(1),
                                     key=len)
    sdks = {}
    for path, version in versions.items():
        sdks.setdefault(os.path.dirname(path), []).append(version)
    for sdks_dir in sdks:
        sdks[sdks_dir].sort(key=lambda v: [int(n) for n in v.split(".")])
    return sdks


def get_macos_sdk_path(config):
    '''macOS: path of the SDK APPLICATION.build_sdk ('' for the default SDK).
    If it does not exist, raises a MacosSdkException with the available SDKs and
    the file to modify: no other SDK is used instead.

    :param config Config: the global configuration
    '''
    version = config.APPLICATION.build_sdk
    path = _find_macos_sdk_path(version)
    if path:
        return path

    application = config.VARS.application
    msg = "%s macOS SDK '%s' not found (%s).\n" % (
        src.printcolors.printcError("ERROR:"), version or "default",
        src.printcolors.printcLabel(application))
    sdks = _available_macos_sdks()
    if not sdks:
        raise src.MacosSdkException(
            msg + "No SDK available, run: xcode-select --install")
    for sdks_dir in sorted(sdks):
        msg += "Available in %s: %s.\n" % (sdks_dir, ", ".join(
            src.printcolors.printcSuccess("'%s'" % v) for v in sdks[sdks_dir]))
    pyconf_name = application + ".pyconf"
    pyconf_path = src.find_file_in_lpath(
        pyconf_name, config.PATHS.APPLICATIONPATH) or pyconf_name
    msg += "Update 'build_sdk' in the APPLICATION section of:\n"
    msg += src.printcolors.printcInfo(pyconf_path)
    raise src.MacosSdkException(msg)


class Builder:
    """Class to handle all construction steps, like cmake, configure, make, ...
    """
    def __init__(self,
                 config,
                 logger,
                 product_name,
                 product_info,
                 options = src.options.OptResult(),
                 check_src=True):
        self.config = config
        self.logger = logger
        self.options = options
        self.product_name = product_name
        self.product_info = product_info
        self.build_dir = src.Path(self.product_info.build_dir)
        self.source_dir = src.Path(self.product_info.source_dir)
        self.install_dir = src.Path(self.product_info.install_dir)
        self.header = ""
        self.debug_mode = False
        self.cmake_build_type = 'Release'
        if "cmake_build_type" in self.config.APPLICATION:
            self.set_cmake_build_type(self.config.APPLICATION.cmake_build_type)
        # keep backward compatibility
        if "debug" in self.config.APPLICATION and self.config.APPLICATION.debug == "yes":
            self.debug_mode = True
            self.cmake_build_type = 'Debug'

        # in case a product defines its own configuration, then use it
        if "cmake_build_type" in self.product_info:
            self.set_cmake_build_type(self.product_info.cmake_build_type)

        # keep backward compatibility
        if "debug" in self.product_info and self.product_info.debug == "yes":
            self.debug_mode = True
            self.cmake_build_type = 'Debug'

        self.verbose_mode = False
        if "verbose" in self.product_info and self.product_info.verbose == "yes":
            self.verbose_mode = True


    # set cmake build type
    def set_cmake_build_type(self, build_type):
        btype = build_type.lower()
        if btype in ['debug', 'relwithdebinfo', 'release', 'minsizerel']:
            if btype ==  'debug':
                self.cmake_build_type = 'Debug'
                self.debug_mode = True
            elif btype ==  'relwithdebinfo':
                self.cmake_build_type = 'RelWithDebInfo'
            elif btype ==  'release':
                self.cmake_build_type = 'Release'
            elif btype ==  'minsizerel':
                self.cmake_build_type = 'MinSizeRel'
        else:
            raise src.SatException("Unknown cmake build mode: {}. Supported values are: Debug, RelWithDebInfo, Release or MinSizeRel".format(build_type))
        return

    # Shortcut method to log in log file.
    def log(self, text, level, showInfo=True):
        self.logger.write(text, level, showInfo)
        self.logger.logTxtFile.write(src.printcolors.cleancolor(text))
        self.logger.flush()

    ##
    # Shortcut method to log a command.
    def log_command(self, command):
        self.log("> %s\n" % command, 5)

    ##
    # Prepares the environment.
    # Build two environment: one for building and one for testing (launch).
    def prepare(self, add_env_launch=False):

        if not self.build_dir.exists():
            # create build dir
            self.build_dir.make()

        self.log('  build_dir   = %s\n' % str(self.build_dir), 4)
        self.log('  install_dir = %s\n' % str(self.install_dir), 4)
        self.log('\n', 4)

        # add products in depend and opt_depend list recursively
        environ_info = src.product.get_product_dependencies(self.config,
                                                            self.product_name,
                                                            self.product_info)

        #environ_info.append(self.product_info.name)

        # create build environment
        self.build_environ = src.environment.SalomeEnviron(self.config,
                                      src.environment.Environ(dict(os.environ)),
                                      True)
        self.build_environ.silent = (self.config.USER.output_verbose_level < 5)
        self.build_environ.set_full_environ(self.logger, environ_info)

        if add_env_launch:
        # create runtime environment
            self.launch_environ = src.environment.SalomeEnviron(self.config,
                                      src.environment.Environ(dict(os.environ)),
                                      False)
            self.launch_environ.silent = True # no need to show here
            self.launch_environ.set_full_environ(self.logger, environ_info)

        for ee in C_COMPILE_ENV_LIST:
            vv = self.build_environ.get(ee)
            if len(vv) > 0:
                self.log("  %s = %s\n" % (ee, vv), 4, False)

        return 0

    @staticmethod
    def _cmake_option_value(options, var):
        import re
        pattern = r'-D%s(?::\w+)?=(?:"([^"]*)"|\'([^\']*)\'|(\S+))' % re.escape(var)
        value = None
        for m in re.finditer(pattern, options or ""):
            value = next(g for g in m.groups() if g is not None)
        return value

    def setup_cmake_options(self, quoted=False):
        if sys.platform != 'darwin':
            return ""

        deploy_target = self.config.APPLICATION.minimal_sdk
        sdk_path = get_macos_sdk_path(self.config)

        cmake_option = " -DCMAKE_OSX_DEPLOYMENT_TARGET=%s" % deploy_target
        cmake_option += " -DCMAKE_OSX_SYSROOT=%s" % sdk_path
        self.build_environ.set("SDKROOT", sdk_path)

        headerpad = "-Wl,-headerpad_max_install_names"
        product_options = ""
        if "cmake_options" in self.product_info:
            product_options = str(self.product_info.cmake_options)
        for var in ("CMAKE_EXE_LINKER_FLAGS",
                    "CMAKE_SHARED_LINKER_FLAGS",
                    "CMAKE_MODULE_LINKER_FLAGS"):
            user_flags = self._cmake_option_value(product_options, var)
            flags = headerpad
            if user_flags and headerpad not in user_flags:
                flags = "%s %s" % (user_flags, headerpad)
            elif user_flags:
                flags = user_flags
            if quoted or " " in flags:
                flags = '"%s"' % flags
            cmake_option += " -D%s=%s" % (var, flags)

        # APPLICATION.brew_env: the Homebrew prefix, /usr/local (always in
        # CMAKE_SYSTEM_PREFIX_PATH) and MacPorts are ignored by the find_*
        # commands (CMake >= 3.23). The formulae of the application are found
        # in BREW_ENV, which is in CMAKE_PREFIX_PATH (see src/brewenv.py).
        if src.brewenv.is_enabled(self.config):
            benv = src.brewenv.generate(self.config, self.logger)
            if benv is not None:
                ignore = benv.cmake_ignore_prefix_path()
                if quoted:
                    ignore = '"%s"' % ignore
                cmake_option += " -DCMAKE_IGNORE_PREFIX_PATH=%s" % ignore

        rpath_enabled = ("rpath" in self.config.APPLICATION
                         and self.config.APPLICATION.rpath == "yes")
        if rpath_enabled:
            dep_lib_dirs = []
            for _, path in self.get_installed_dependencies():
                for sub in ("lib", "lib64"):
                    d = os.path.realpath(os.path.join(path, sub))
                    if os.path.isdir(d):
                        dep_lib_dirs.append(d)

            rpaths = ["@loader_path/../lib",   # bin/*       -> lib/
                      "@loader_path",          # lib/*.dylib -> lib/
                      "@loader_path/.."]       # plugins lib/<sous-dossier>/*.dylib
            rpaths += dep_lib_dirs
            rpaths = list(dict.fromkeys(rpaths))

            rpath_value = ";".join(rpaths)
            if quoted:
                rpath_value = '"%s"' % rpath_value

            cmake_option += " -DCMAKE_MACOSX_RPATH=ON"
            cmake_option += " -DCMAKE_SKIP_BUILD_RPATH=OFF"
            cmake_option += " -DCMAKE_BUILD_WITH_INSTALL_RPATH=OFF"
            cmake_option += " -DCMAKE_INSTALL_RPATH_USE_LINK_PATH=ON"
            cmake_option += " -DCMAKE_INSTALL_RPATH=%s" % rpath_value
        else:
            cmake_option += " -DCMAKE_MACOSX_RPATH=OFF"
            cmake_option += " -DCMAKE_INSTALL_NAME_DIR=%s" % os.path.join(
                                                    str(self.install_dir), "lib")
        return cmake_option

    ##
    # Runs cmake with the given options.
    def cmake(self, options=""):

        cmake_option = options
        if "cmake_build_type" in self.config.APPLICATION:
            self.set_cmake_build_type(self.config.APPLICATION.cmake_build_type)
        # keep backward compatibility
        if "debug" in self.config.APPLICATION and self.config.APPLICATION.debug == "yes":
            self.debug_mode = True
            self.cmake_build_type = 'Debug'

        if 'cmake_options' in self.product_info:
            cmake_option += " %s " % " ".join(
                                        self.product_info.cmake_options.split())

        # in case a product defines its own configuration, then use it
        if "cmake_build_type" in self.product_info:
            self.set_cmake_build_type(self.product_info.cmake_build_type)

        # add cmake build_type options
        cmake_option += " -DCMAKE_BUILD_TYPE=" + self.cmake_build_type

        # add verbose option if specified in application for this product.
        if self.verbose_mode:
            cmake_option += " -DCMAKE_VERBOSE_MAKEFILE=ON"

        if sys.platform == 'darwin':
            cmake_option += self.setup_cmake_options(quoted=True)

        # In case CMAKE_GENERATOR is defined in environment, 
        # use it in spite of automatically detect it
        if 'cmake_generator' in self.config.APPLICATION:
            cmake_option += " -G \"%s\" -A x64 " % self.config.APPLICATION.cmake_generator
        command = ("cmake %s -DCMAKE_INSTALL_PREFIX=%s %s" %
                            (cmake_option, self.install_dir, self.source_dir))

        self.log_command(command)
        # for key in sorted(self.build_environ.environ.environ.keys()):
            # print key, "  ", self.build_environ.environ.environ[key]
        res = subprocess.call(command,
                              shell=True,
                              cwd=str(self.build_dir),
                              env=self.build_environ.environ.environ,
                              stdout=self.logger.logTxtFile,
                              stderr=subprocess.STDOUT)

        self.put_txt_log_in_appli_log_dir("cmake")
        if res == 0:
            return res
        else:
            return 1

    def get_installed_dependencies(self):
        deps = src.product.get_product_dependencies(self.config,
                                                    self.product_name,
                                                    self.product_info)
        installed = []
        for dep_name in deps:
            dep_info = src.product.get_product_config(self.config, dep_name)
            if (not src.product.product_compiles(dep_info)
                    or src.product.product_is_native(dep_info)):
                continue
            if src.product.check_installation(self.config, dep_info):
                installed.append((dep_name, dep_info.install_dir))
        return installed

    def setup_configure_options(self):
        if sys.platform != 'darwin':
            return ""
        deploy_target = self.config.APPLICATION.minimal_sdk

        def get(name):
            return (self.build_environ.get(name) or "").strip()

        def prepend(name, value):
            current = get(name)
            return "%s %s" % (current, value) if current else value

        dep_lib_dirs = []
        for _, path in self.get_installed_dependencies():
            for sub in ("lib", "lib64"):
                d = os.path.join(path, sub)
                if os.path.isdir(d):
                    dep_lib_dirs.append(d)

        sdkroot = get_macos_sdk_path(self.config)
        osx_flags = "-isysroot %s -mmacosx-version-min=%s" % (sdkroot, deploy_target)

        ldflags = prepend("LDFLAGS", osx_flags) + " -Wl,-headerpad_max_install_names"
        rpath_enabled = ("rpath" in self.config.APPLICATION
                         and self.config.APPLICATION.rpath == "yes")
        if rpath_enabled:
            ldflags += " -Wl,-rpath,@loader_path"
        for d in dep_lib_dirs:
            ldflags += " -L%s" % d
            if rpath_enabled:
                ldflags += " -Wl,-rpath,%s" % d

        options = (
            'CFLAGS="%s" CXXFLAGS="%s" OBJCFLAGS="%s" CPPFLAGS="%s" LDFLAGS="%s"'
            % (prepend("CFLAGS", osx_flags),
               prepend("CXXFLAGS", osx_flags),
               prepend("OBJCFLAGS", osx_flags),
               prepend("CPPFLAGS", "-isysroot %s" % sdkroot),
               ldflags)
        )
        options += self.apple_silicon_host_options()
        return options

    ##
    # Apple Silicon: build/host type of the autotools configure scripts,
    # added to SAT_CONFIGURE_OPTIONS.
    #
    # "uname -p" returns "arm" on Apple Silicon: the old config.guess scripts
    # shipped by some products then detect a 32-bit ARM host
    # (arm-apple-darwin). Most products do not care, but some silently change
    # their build: omniORB/omniORBpy add -D__arm__, which enables
    # OMNI_MIXED_ENDIAN_DOUBLE (every CORBA double gets its two 32-bit words
    # swapped between Python and C++).
    #
    # --build/--host alone is not enough: configure passes the triplet to
    # config.sub, and the old ones reject it ("machine `aarch64-apple' not
    # recognized", omniORBpy 4.2.5). The cache variables ac_cv_build and
    # ac_cv_host, given as configure arguments like CFLAGS=..., make configure
    # use the triplet as is ("checking build system type... (cached)"):
    # neither config.guess nor config.sub is run. Build and host are
    # identical: no cross-compilation mode.
    @staticmethod
    def apple_silicon_host_options():
        if sys.platform != "darwin" or platform.machine() != "arm64":
            return ""
        triplet = "aarch64-apple-darwin" + platform.release()
        return (" --build={0} --host={0}"
                " ac_cv_build={0} ac_cv_host={0}").format(triplet)

    ##
    # Runs build_configure with the given options.
    def build_configure(self, options=""):

        if 'buildconfigure_options' in self.product_info:
            options += " %s " % self.product_info.buildconfigure_options

        command = str('%s/build_configure') % (self.source_dir)
        command = command + " " + options
        self.log_command(command)

        res = subprocess.call(command,
                              shell=True,
                              cwd=str(self.build_dir),
                              env=self.build_environ.environ.environ,
                              stdout=self.logger.logTxtFile,
                              stderr=subprocess.STDOUT)
        self.put_txt_log_in_appli_log_dir("build_configure")
        if res == 0:
            return res
        else:
            return 1

    ##
    # Runs configure with the given options.
    def configure(self, options=""):

        if 'configure_options' in self.product_info:
            options += " %s " % self.product_info.configure_options

        command = "%s/configure --prefix=%s" % (self.source_dir,
                                                str(self.install_dir))

        command = command + " " + options
        self.log_command(command)

        res = subprocess.call(command,
                              shell=True,
                              cwd=str(self.build_dir),
                              env=self.build_environ.environ.environ,
                              stdout=self.logger.logTxtFile,
                              stderr=subprocess.STDOUT)
        
        self.put_txt_log_in_appli_log_dir("configure")
        if res == 0:
            return res
        else:
            return 1

    ##
    # Runs make to build the module.
    def make(self, nb_proc, make_opt=""):

        # make
        command = 'make'
        command = command + " -j" + str(nb_proc)
        command = command + " " + make_opt
        self.log_command(command)
        res = subprocess.call(command,
                              shell=True,
                              cwd=str(self.build_dir),
                              env=self.build_environ.environ.environ,
                              stdout=self.logger.logTxtFile,
                              stderr=subprocess.STDOUT)
        self.put_txt_log_in_appli_log_dir("make")
        if res == 0:
            return res
        else:
            return 1
    
    ##
    # Runs msbuild to build the module.
    def wmake(self,nb_proc, opt_nb_proc = None):

        hh = 'MSBUILD /m:%s' % str(nb_proc)
        if self.debug_mode:
            hh += " " + src.printcolors.printcWarning("DEBUG")
        # make
        command = 'msbuild'
        command+= " /maxcpucount:" + str(nb_proc)
        command+= " /p:Configuration={}  /p:Platform=x64 ".format(self.cmake_build_type)
        command = command + " ALL_BUILD.vcxproj"

        self.log_command(command)
        res = subprocess.call(command,
                              shell=True,
                              cwd=str(self.build_dir),
                              env=self.build_environ.environ.environ,
                              stdout=self.logger.logTxtFile,
                              stderr=subprocess.STDOUT)

        self.put_txt_log_in_appli_log_dir("make")
        if res == 0:
            return res
        else:
            return 1

    ##
    # Runs 'make install'.
    def install(self):
        if src.architecture.is_windows():
            command = 'msbuild INSTALL.vcxproj'
            command+= ' /p:Configuration={}  /p:Platform=x64 '.format(self.cmake_build_type)
        else :
            command = 'make install'
        self.log_command(command)

        res = subprocess.call(command,
                              shell=True,
                              cwd=str(self.build_dir),
                              env=self.build_environ.environ.environ,
                              stdout=self.logger.logTxtFile,
                              stderr=subprocess.STDOUT)

        res_check=self.check_install()
        if res_check > 0 :
            self.log_command("Error in sat check install - some files are not installed!")
        self.put_txt_log_in_appli_log_dir("makeinstall")

        res+=res_check
        if res == 0:
            return res
        else:
            return 1

    # this function checks wether a list of file patterns (specified by check_install keyword) 
    # exixts after the make install. The objective is to ensure the installation is complete.
    # patterns are given relatively to the install dir of the product
    def check_install(self):
        res=0
        if "check_install" in self.product_info:
            self.log_command("Check installation of files")
            for pattern in self.product_info.check_install:
                # pattern is given relatively to the install dir
                complete_pattern=os.path.join(self.product_info.install_dir, pattern) 
                self.log_command("    -> check %s" % complete_pattern)
                # expansion of pattern : takes into account environment variables and unix shell rules
                list_of_path=glob.glob(os.path.expandvars(complete_pattern))
                if not list_of_path:
                    # we expect to find at least one entry, if not we consider the test failed
                    res+=1
                    self.logger.write("Error, sat check install failed for file pattern %s\n" % complete_pattern, 1)
                    self.log_command("Error, sat check install failed for file pattern %s" % complete_pattern)
        return res

    ##
    # Runs 'make_check'.
    def check(self, command=""):
        if src.architecture.is_windows():
            cmd = 'msbuild RUN_TESTS.vcxproj /p:Configuration={}  /p:Platform=x64 '.format(self.cmake_build_type)
        else :
            if self.product_info.build_source=="autotools" :
                cmd = 'make check'
            else:
                cmd = 'make test'

        if command:
            cmd = command

        self.log_command(cmd)
        self.log_command("For more detailed logs, see test logs in %s" % self.build_dir)

        res = subprocess.call(cmd,
                              shell=True,
                              cwd=str(self.build_dir),
                              env=self.launch_environ.environ.environ,
                              stdout=self.logger.logTxtFile,
                              stderr=subprocess.STDOUT)

        self.put_txt_log_in_appli_log_dir("makecheck")
        if res == 0:
            return res
        else:
            return 1

    ##
    # Performs a default build for this module.
    def do_default_build(self,
                         build_conf_options="",
                         configure_options="",
                         show_warning=True):
        use_autotools = False
        if 'use_autotools' in self.product_info:
            uc = self.product_info.use_autotools
            if uc in ['always', 'yes']: 
                use_autotools = True
            elif uc == 'option': 
                use_autotools = self.options.autotools


        self.use_autotools = use_autotools

        use_ctest = False
        if 'use_ctest' in self.product_info:
            uc = self.product_info.use_ctest
            if uc in ['always', 'yes']: 
                use_ctest = True
            elif uc == 'option': 
                use_ctest = self.options.ctest

        self.use_ctest = use_ctest

        if show_warning:
            cmd = ""
            if use_autotools: cmd = "(autotools)"
            if use_ctest: cmd = "(ctest)"

            self.log("\n", 4, False)
            self.log("%(module)s: Run default compilation method %(cmd)s\n" % \
                { "module": self.module, "cmd": cmd }, 4)

        if use_autotools:
            if not self.prepare(): return self.get_result()
            if not self.build_configure(
                                   build_conf_options): return self.get_result()
            if not self.configure(configure_options): return self.get_result()
            if not self.make(): return self.get_result()
            if not self.install(): return self.get_result()
            if not self.clean(): return self.get_result()

        else: # CMake
            if self.config.VARS.dist_name=='Win':
                if not self.wprepare(): return self.get_result()
                if not self.cmake(): return self.get_result()
                if not self.wmake(): return self.get_result()
                if not self.install(): return self.get_result()
                if not self.clean(): return self.get_result()
            else :
                if not self.prepare(): return self.get_result()
                if not self.cmake(): return self.get_result()
                if not self.make(): return self.get_result()
                if not self.install(): return self.get_result()
                if not self.clean(): return self.get_result()

        return self.get_result()

    ##
    # Performs a build with a script.
    def do_python_script_build(self, script, nb_proc):
        # script found
        self.logger.write(_("Compile %(product)s using script %(script)s\n") % \
            { 'product': self.product_info.name,
             'script': src.printcolors.printcLabel(script) }, 4)
        try:
            import imp
            product = self.product_info.name
            pymodule = imp.load_source(product + "_compile_script", script)
            self.nb_proc = nb_proc
            retcode = pymodule.compil(self.config, self, self.logger)
        except Exception:
            __, exceptionValue, exceptionTraceback = sys.exc_info()
            self.logger.write(str(exceptionValue), 1)
            import traceback
            traceback.print_tb(exceptionTraceback)
            traceback.print_exc()
            retcode = 1
        finally:
            self.put_txt_log_in_appli_log_dir("script")

        return retcode


    def complete_environment(self, make_options):
        assert self.build_environ is not None
        # pass additional variables to environment 
        # (may be used by the build script)
        self.build_environ.set("APPLICATION_NAME", self.config.APPLICATION.name)
        self.build_environ.set("PRODUCT_NAME", self.product_name)
        self.build_environ.set("SOURCE_DIR", str(self.source_dir))
        self.build_environ.set("INSTALL_DIR", str(self.install_dir))
        self.build_environ.set("PRODUCT_INSTALL", str(self.install_dir))
        self.build_environ.set("BUILD_DIR", str(self.build_dir))
        self.build_environ.set("PRODUCT_BUILD", str(self.build_dir))
        self.build_environ.set("MAKE_OPTIONS", make_options)
        self.build_environ.set("DIST_NAME", self.config.VARS.dist_name)
        self.build_environ.set("DIST_VERSION", self.config.VARS.dist_version)
        self.build_environ.set("DIST", self.config.VARS.dist)
        self.build_environ.set("VERSION", self.product_info.version)
        single_install_dir = os.path.join(self.config.APPLICATION.workdir,
                                          self.config.INTERNAL.config.install_dir,
                                          self.config.INTERNAL.config.single_install_dir)
        self.build_environ.set("SINGLE_INSTALL_DIR", single_install_dir)

        configure_options = self.setup_configure_options()
        self.build_environ.set("SAT_CONFIGURE_OPTIONS", configure_options)

        setup_cmake_options = self.setup_cmake_options()
        self.build_environ.set("SAT_CMAKE_OPTIONS", setup_cmake_options)

        # if product is in hpc mode, set SAT_HPC to 1 
        # in order for the compilation script to take it into account
        if src.product.product_is_hpc(self.product_info):
            self.build_environ.set("SAT_HPC", "1")
        if self.debug_mode:
            self.build_environ.set("SAT_DEBUG", "1")
        if "cmake_build_type" in self.config.APPLICATION:
            self.set_cmake_build_type(self.config.APPLICATION.cmake_build_type)
            self.build_environ.set("SAT_CMAKE_BUILD_TYPE", self.cmake_build_type)
        if self.verbose_mode:
            self.build_environ.set("SAT_VERBOSE", "1")


    def do_batch_script_build(self, script, nb_proc):

        if src.architecture.is_windows():
            make_options = "/maxcpucount:%s" % nb_proc
        else :
            make_options = "-j%s" % nb_proc

        self.log_command("  " + _("Run build script %s\n") % script)
        self.complete_environment(make_options)

        res = subprocess.call(script, 
                              shell=True,
                              stdout=self.logger.logTxtFile,
                              stderr=subprocess.STDOUT,
                              cwd=str(self.build_dir),
                              env=self.build_environ.environ.environ)

        res_check=self.check_install()
        if res_check > 0 :
            self.log_command("Error in sat check install - some files are not installed!")

        self.put_txt_log_in_appli_log_dir("script")
        res += res_check
        if res == 0:
            return res
        else:
            return 1

    def do_script_build(self, script, number_of_proc=0):
        # define make options (may not be used by the script)
        if number_of_proc==0:
            nb_proc = src.get_cfg_param(self.product_info,"nb_proc", 0)
            if nb_proc == 0: 
                nb_proc = self.config.VARS.nb_proc
        else:
            nb_proc = min(number_of_proc, self.config.VARS.nb_proc)

        extension = script.split('.')[-1]
        if extension in ["bat","sh"]:
            return self.do_batch_script_build(script, nb_proc)
        if extension == "py":
            return self.do_python_script_build(script, nb_proc)

        msg = _("The script %s must have .sh, .bat or .py extension." % script)
        raise src.SatException(msg)

    def put_txt_log_in_appli_log_dir(self, file_name):
        '''Put the txt log (that contain the system logs, like make command
           output) in the directory <APPLICATION DIR>/LOGS/<product_name>/

        :param file_name Str: the name of the file to write
        '''
        if self.logger.logTxtFile == sys.__stdout__:
            return
        dir_where_to_put = os.path.join(self.config.APPLICATION.workdir,
                                        "LOGS",
                                        self.product_info.name)
        file_path = os.path.join(dir_where_to_put, file_name)
        src.ensure_path_exists(dir_where_to_put)
        # write the logTxtFile copy it to the destination, and then recreate 
        # it as it was
        self.logger.logTxtFile.close()
        shutil.move(self.logger.txtFilePath, file_path)
        self.logger.logTxtFile = open(str(self.logger.txtFilePath), 'w')
        self.logger.logTxtFile.write(open(file_path, "r").read())

