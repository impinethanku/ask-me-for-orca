"""Run every popup test and fail unless each expected test really ran on this OS.

    python scripts/check_ran.py [--os windows|linux|mac] [--out result.json] [--run-id ID]
    python scripts/check_ran.py --update-expected

A test may be skipped only when scripts/allowed_skips.json lists its exact ID for this OS.
A test missing from scripts/expected_tests.json, or listed there but not run, fails the check.
"""
import argparse
import faulthandler
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
POPUP = ROOT / "popup"
EXPECTED = ROOT / "scripts" / "expected_tests.json"
ALLOWED = ROOT / "scripts" / "allowed_skips.json"
MODULE_SKIP = "unittest.loader.ModuleSkipped."
FAILED_IMPORT = "unittest.loader._FailedTest."
CLASS_FIXTURE = re.compile(r"^(setUpClass|tearDownClass|setUpModule|tearDownModule) \((.+)\)$")


def this_os():
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    if sys.platform.startswith("linux"):
        return "linux"
    raise SystemExit("Unknown OS: " + sys.platform)


def tree_hash(root, files):
    """sha256 over "path\\0content" for each relative path, sorted. A missing file raises."""
    digest = hashlib.sha256()
    for name in sorted(f.replace("\\", "/") for f in files):
        digest.update(name.encode("utf-8") + b"\0")
        digest.update((Path(root) / name).read_bytes())
    return digest.hexdigest()


def manifest_hash(root):
    """Hash of the files named in manifest.txt, or None when there is no manifest (CI)."""
    manifest = Path(root) / "manifest.txt"
    if not manifest.exists():
        return None
    files = [line for line in manifest.read_text(encoding="utf-8").splitlines() if line]
    return tree_hash(root, files)


class Recorder(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcome = {}

    def mark(self, test, status, detail=""):
        self.outcome[test.id()] = {"status": status, "detail": detail}

    def addSuccess(self, test):
        super().addSuccess(test)
        if test.id() not in self.outcome:
            self.mark(test, "ok")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.mark(test, "fail", self._exc_info_to_string(err, test)[-2000:])

    def addError(self, test, err):
        super().addError(test, err)
        self.mark(test, "error", self._exc_info_to_string(err, test)[-2000:])

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.mark(test, "skipped", str(reason))

    def addSubTest(self, test, subtest, err):
        # A failing subTest never reaches addSuccess/addFailure for its test, so record it on the test's own ID.
        super().addSubTest(test, subtest, err)
        if err is not None:
            failed = issubclass(err[0], test.failureException)
            detail = "%s: %s" % (subtest.id(), self._exc_info_to_string(err, test)[-1800:])
            self.mark(test, "fail" if failed else "error", detail)

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.mark(test, "fail", "expected failure is not allowed")

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.mark(test, "fail", "unexpected success")


def test_ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from test_ids(item)
        else:
            yield item.id()


def expand(outcome, expected):
    """Spread module and class level skips or errors over the expected IDs they cover."""
    tests, problems = {}, []
    for tid, result in outcome.items():
        prefix = None
        if tid.startswith(MODULE_SKIP):
            prefix = tid[len(MODULE_SKIP):] + "."
        elif tid.startswith(FAILED_IMPORT):
            problems.append("import failed: %s: %s" % (tid[len(FAILED_IMPORT):], result["detail"][-300:]))
            continue
        else:
            fixture = CLASS_FIXTURE.match(tid)
            if fixture:
                if result["status"] != "skipped":
                    problems.append("%s failed: %s" % (tid, result["detail"][-300:]))
                    continue
                prefix = fixture.group(2) + "."
        if prefix is None:
            tests[tid] = result
            continue
        covered = [e for e in expected if e.startswith(prefix)]
        if not covered:
            problems.append("%s skipped but no expected test starts with %s" % (tid, prefix))
        for e in covered:
            tests.setdefault(e, {"status": "skipped", "detail": result["detail"], "via": tid})
    return tests, problems


def run_tests(verbosity):
    loader = unittest.TestLoader()
    sys.path.insert(0, str(POPUP))
    suite = loader.discover(str(POPUP), pattern="test_*.py", top_level_dir=str(POPUP))
    discovered = list(test_ids(suite))
    runner = unittest.TextTestRunner(resultclass=Recorder, verbosity=verbosity, stream=sys.stderr)
    result = runner.run(suite)
    return discovered, result.outcome, list(loader.errors)


def judge(osname, tests, problems, expected, allowed, ci=False):
    for tid in expected:
        if tid not in tests:
            problems.append("expected but not run: " + tid)
    for tid, result in sorted(tests.items()):
        if tid not in expected:
            problems.append("not in expected_tests.json: " + tid)
        if result["status"] in ("fail", "error"):
            problems.append("%s %s" % (result["status"], tid))
        elif result["status"] == "skipped" and not (osname in allowed.get(tid, {}) or ci and osname + "-ci" in allowed.get(tid, {})):
            problems.append("skipped without permission on %s: %s (%s)" % (osname, tid, result["detail"]))
    ran = sum(1 for r in tests.values() if r["status"] != "skipped")
    if ran == 0:
        problems.append("no test ran")
    return ran


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--os", dest="osname", choices=["windows", "linux", "mac"], default=None)
    parser.add_argument("--out")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--update-expected", action="store_true")
    parser.add_argument("-q", "--quiet", action="store_true")
    parser.add_argument("--ci", action="store_true",
                        help="also allow skips listed under <os>-ci (window tests GitHub runners can't show)")
    parser.add_argument("--hang-after", type=int, default=0, help="print every thread's stack and exit after N seconds")
    args = parser.parse_args()
    osname = args.osname or this_os()
    if osname != this_os():
        raise SystemExit("--os %s given but this is %s" % (osname, this_os()))
    # Hash before the tests run, so files the tests write don't change it.
    source_hash = manifest_hash(ROOT)
    expected = json.loads(EXPECTED.read_text(encoding="utf-8")) if EXPECTED.exists() else []
    allowed = json.loads(ALLOWED.read_text(encoding="utf-8")) if ALLOWED.exists() else {}
    if args.hang_after:
        faulthandler.dump_traceback_later(args.hang_after, exit=True)
    started = time.time()
    discovered, outcome, load_errors = run_tests(1 if args.quiet else 2)

    if args.update_expected:
        broken = [t for t in outcome if t.startswith(FAILED_IMPORT)] + list(load_errors)
        if broken:
            # A module that failed to import has no IDs here, so rewriting the list would drop its tests.
            print("expected_tests.json not changed: fix the import errors first")
            for b in broken:
                print("  " + b[-300:])
            return 1
        # Modules skipped at import on this OS keep the IDs another OS found.
        skipped_modules = [t[len(MODULE_SKIP):] + "." for t in outcome if t.startswith(MODULE_SKIP)]
        kept = [e for e in expected if any(e.startswith(m) for m in skipped_modules)]
        found = [t for t in discovered if not t.startswith((MODULE_SKIP, FAILED_IMPORT))]
        new = sorted(set(found) | set(kept))
        EXPECTED.write_text(json.dumps(new, indent=1) + "\n", encoding="utf-8")
        print("expected_tests.json: %d tests (%d added, %d removed)"
              % (len(new), len(set(new) - set(expected)), len(set(expected) - set(new))))
        return 0

    tests, problems = expand(outcome, expected)
    problems += ["load error: " + e[-300:] for e in load_errors]
    ran = judge(osname, tests, problems, expected, allowed, args.ci)
    skipped = sum(1 for r in tests.values() if r["status"] == "skipped")
    report = {
        "run_id": args.run_id, "os": osname, "status": "fail" if problems else "pass",
        "python": sys.version.split()[0], "hash": source_hash, "seconds": round(time.time() - started, 1),
        "expected": len(expected), "ran": ran, "skipped": skipped, "problems": problems, "tests": tests,
    }
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\n%s: %s, ran %d, skipped %d, expected %d, %.0fs"
          % (osname, report["status"].upper(), ran, skipped, len(expected), report["seconds"]))
    for p in problems:
        print("  PROBLEM " + p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
