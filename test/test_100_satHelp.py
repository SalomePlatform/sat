#!/usr/bin/env python

import unittest

import src.debug as DBG
import src.loggingSimple as LOG
import src.salomeTools as SAT


class TestCase(unittest.TestCase):
    """Test the sat --help commands"""

    debug = False

    def tearDown(self):
        logger = LOG.getUnittestLogger()
        logs = logger.getLogsAndClear()
        self.assertFalse("ERROR" in logs)
        self.assertFalse("CRITICAL" in logs)

    def test_000(self):
        logger = LOG.getUnittestLogger()
        if self.debug:
            DBG.push_debug(True)
        SAT.setNotLocale()

    def test_999(self):
        SAT.setLocale()
        if self.debug:
            DBG.pop_debug()

    def test_010(self):
        cmd = "sat --help"
        res = SAT.launchSat(cmd)
        assert res.isOk()
        out = res.getValue().decode("utf-8")
        assert " - config" in out
        assert " - prepare" in out
        assert " - compile" in out

    def test_011(self):
        logger = LOG.getUnittestLogger()
        cmd = "--help"
        s = SAT.Sat(logger)
        returnCode = s.execute_cli(cmd)
        assert returnCode.isOk()
        logs = logger.getLogs()
        DBG.write("test_011 logger", logs)
        assert " - config" in logs
        assert " - prepare" in logs
        assert " - compile" in logs

    def test_030(self):
        cmd = "sat config --help"
        returnCode = SAT.launchSat(cmd)
        assert returnCode.isOk()
        out = returnCode.getValue().decode("utf-8")
        DBG.write("test_030 stdout", out)
        assert "--value" in out

    def test_031(self):
        logger = LOG.getUnittestLogger()
        cmd = "config --help"
        s = SAT.Sat(logger)
        returnCode = s.execute_cli(cmd)
        assert returnCode.isOk()
        logs = logger.getLogs()
        DBG.write("test_031 logger", logs)
        assert "--help" in logs

    def test_032(self):
        logger = LOG.getUnittestLogger()
        cmd = "prepare --help"
        s = SAT.Sat(logger)
        returnCode = s.execute_cli(cmd)
        assert returnCode.isOk()
        logs = logger.getLogs()
        DBG.write("test_031 logger", logs)
        assert "--help" in logs

    def test_040(self):
        logger = LOG.getUnittestLogger()
        cmd = "config --list"
        s = SAT.Sat(logger)
        returnCode = s.execute_cli(cmd)
        assert returnCode.isOk()
        logs = logger.getLogs()

    def test_050(self):
        cmds = SAT.getCommandsList()
        DBG.write("test_050 getCommandsList", cmds)
        for c in cmds:
            if c == "jobs":  ## paramiko is required for jobs command
                continue
            cmd = "sat %s --help" % c
            DBG.write("test_050", cmd)
            returnCode = SAT.launchSat(cmd)
            if not returnCode.isOk():
                DBG.write("test_050 %s" % cmd, returnCode.getValue(), True)
            assert returnCode.isOk()
            out = returnCode.getValue().decode("utf-8")
            DBG.write("test_050 %s stdout" % c, out)
            assert "The %s command" % c in out

    def test_051(self):
        logger = LOG.getUnittestLogger()
        cmds = SAT.getCommandsList()
        for c in cmds:
            if c == "jobs":  ## paramiko is required for jobs command
                continue
            cmd = "%s --help" % c
            DBG.write("test_051", cmd)
            s = SAT.Sat(logger)
            returnCode = s.execute_cli(cmd)
            assert returnCode.isOk()
            logs = logger.getLogsAndClear()
            DBG.write(cmd, logs)


if __name__ == "__main__":
    unittest.main(exit=False)
