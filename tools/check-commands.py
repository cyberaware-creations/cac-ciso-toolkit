#!/usr/bin/env python3
"""CAC-CD-1 — every command an engine accepts is a command the docs name.

The v0.44.0 release note said BL-115's fix came *"with a check that compares the list against
`COMMANDS`"*. **No such check existed.** Grepping every `.py`, `.sh` and `.md` found exactly one
consumer of any engine's `COMMANDS` outside its own file — `policy-register/evals/no-deletion.sh`
reading policy-register's to assert no subcommand deletes anything. `SKILL.md` was honest where
the changelog was not: it said the list *"can be checked against `COMMANDS` rather than trusted"*.

For a repo whose Gate 1 is *nothing shipped contradicts what the docs say it does*, a release
note claiming a guard that was never written is the defect in the document a reader trusts most
about what changed. This file is that guard, built (BL-192).

TWO DEFECTS, AND THEY ARE NOT THE SAME SHAPE.

  1. HELP DRIFT — the command exists and `--help` does not list it, so a user cannot discover
     it at the terminal. Only possible in the three engines whose `main()` does
     `print(__doc__)`: their help text is prose somebody maintains by hand. **Two of the three
     were affected** — `import-findings` in risk-register and `crosswalk` in nist-csf, both
     real commands with handlers, named in `SKILL.md`, absent from the text `--help` prints.
     The nine argparse engines generate help from `add_parser`, so theirs **cannot** drift, and
     this check says so rather than pretending to have tested it.

  2. DOC DRIFT — the command exists and no shipped document names it. Possible everywhere, and
     it was nearly everywhere: `vendor-register` had 8 of 20 undocumented.

  3. EXAMPLE DRIFT (BL-297) — the command exists and is documented, but the worked example
     the docs give for it is refused by the engine's own parser. `vendor-register/SKILL.md`
     showed `set-scale --levels low moderate high --by CISO`; the engine takes one comma list
     and has no `--by`, so the first person to copy the example got "unrecognized arguments".
     For every argparse engine, each literal invocation in a fenced block of its docs is fed to
     `build_parser().parse_args()` — PARSED, never run, so nothing is written. Lines carrying a
     placeholder (`<file>`, `...`, `$VAR`, `[--opt]`) are skipped, because they are templates
     rather than commands. Docstring engines are not checked: they have no parser to ask.

WHICH DOCUMENTS COUNT (BL-192 Q1, decided 2026-08-10). `SKILL.md` **and** the skill's
`references/*.md`. The question this check answers is *can a reader of the shipped docs discover
this command*, and a `references/` page is shipped documentation the `SKILL.md` points at.
Counting `SKILL.md` alone would force a command documented in depth under `references/` to be
duplicated into the index page in order to satisfy a checker, which is the tool dictating where
prose lives. Three commands are documented exactly that way today.

ANTI-VACUITY IS THE POINT, NOT A DETAIL. An engine this file parses to zero commands **fails**.
A checker that reports success without having tested anything is precisely the defect being
fixed here, and it is the one that survives longest, because it looks identical to working.

Usage:  check-commands.py [repo-root]
        check-commands.py --self-test
"""
import ast
import contextlib
import glob
import importlib.util
import io
import os
import re
import shlex
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.abspath(os.path.join(_HERE, ".."))

# The registry is EXPLICIT, like check-twins.py's. A glob over skills/*/scripts/*.py would go
# green the day a directory is renamed, and would silently drop an engine rather than fail.
# `helpFrom` records how each engine produces `--help`, because that decides whether defect 1
# is even reachable for it — and stating it per engine is how a future conversion to argparse
# gets noticed here instead of quietly disabling a check.
ENGINES = (
    ("risk-register", "score_register.py", "docstring"),
    ("nist-csf", "profile_analysis.py", "docstring"),
    ("nist-csf", "csfa_compat.py", "docstring"),
    ("vendor-register", "vendor_register.py", "argparse"),
    ("ai-register", "ai_register.py", "argparse"),
    ("board-pack", "assemble_pack.py", "argparse"),
    ("incident-materiality", "incident_analysis.py", "argparse"),
    ("business-context", "business_context.py", "argparse"),
    ("exceptions-register", "exceptions_register.py", "argparse"),
    ("metrics-register", "metrics_analysis.py", "argparse"),
    ("attention-surface", "attention_surface.py", "argparse"),
    ("policy-register", "policy_register.py", "argparse"),
)

# `self-test` and `validate` are engine plumbing rather than a CISO's vocabulary, and every
# skill's docs mention them where they matter. Exempted BY NAME with the reason here, never by
# a pattern: an exemption that matches a shape rather than a string grows silently.
_NOT_USER_FACING = {
    "self-test": "the engine's own test entry point, run by CI and named in tools/README.md",
}


def commands_of(source: str) -> set:
    """Every subcommand an engine accepts, from its own source.

    Two idioms, and both are read from the AST rather than by regex: a module-level `COMMANDS`
    dict whose keys are the command names, and `add_parser("name")` calls. An engine may use
    either; several use one and expose the other privately.
    """
    tree = ast.parse(source)
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (isinstance(target, ast.Name) and target.id == "COMMANDS"
                        and isinstance(node.value, ast.Dict)):
                    for key in node.value.keys:
                        if isinstance(key, ast.Constant) and isinstance(key.value, str):
                            names.add(key.value)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_parser" and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)):
            names.add(node.args[0].value)
    return names


def _mentions(text: str, cmd: str) -> bool:
    """Is `cmd` named in this prose as a command, not merely as a substring?

    Bounded on both sides by something that is not a word character or a hyphen, so `add` does
    not match inside `add-theme` and `export` does not match inside `export-findings`. That
    distinction is the whole reason this is not a plain `in` test: the undocumented commands
    found here are overwhelmingly the hyphenated ones, and every one of them contains a
    documented shorter command as a prefix.
    """
    return re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(cmd), text) is not None


def docs_text(repo: str, skill: str) -> str:
    """SKILL.md plus every references/*.md — the shipped documentation surface (Q1)."""
    parts = []
    base = os.path.join(repo, "skills", skill)
    for rel in ["SKILL.md"]:
        path = os.path.join(base, rel)
        if os.path.isfile(path):
            parts.append(open(path, encoding="utf-8").read())
    refs = os.path.join(base, "references")
    if os.path.isdir(refs):
        for name in sorted(os.listdir(refs)):
            if name.endswith(".md"):
                parts.append(open(os.path.join(refs, name), encoding="utf-8").read())
    return "\n".join(parts)


# A line is a template, not a command, when it carries any of these. Skipped rather than parsed,
# because `<store.vnd>` is not a file name and `[--json]` is not an argument.
_PLACEHOLDER = re.compile(r"<[^>]+>|\.\.\.|…|\$\(|\$\{|\$[A-Za-z_]|\[|\|")


def doc_examples(repo: str, skill: str, script: str):
    """(document, line, argv) for every literal `<script> <command> ...` in a fenced block."""
    base = os.path.join(repo, "skills", skill)
    docs = [os.path.join(base, "SKILL.md")]
    docs += sorted(glob.glob(os.path.join(base, "references", "*.md")))
    out = []
    for path in docs:
        if not os.path.isfile(path):
            continue
        text = open(path, encoding="utf-8").read()
        for block in re.findall(r"```[a-z]*\n(.*?)```", text, re.S):
            for line in re.sub(r"\\\n\s*", " ", block).split("\n"):
                at = line.find(script + " ")
                if at < 0 or line.lstrip().startswith("#"):
                    continue
                rest = line[at + len(script):].split(" #")[0]
                if _PLACEHOLDER.search(rest):
                    continue
                try:
                    argv = shlex.split(rest)
                except ValueError:
                    continue
                if argv and not argv[0].startswith("-"):
                    out.append((os.path.relpath(path, repo), line.strip(), argv))
    return out


def example_problems(repo: str, skill: str, script: str):
    """(problems, examples parsed, had a parser). Each documented example, fed to the engine's
    own parser. An engine with no `build_parser` has nothing to ask and is not counted."""
    path = os.path.join(repo, "skills", skill, "scripts", script)
    spec = importlib.util.spec_from_file_location("_cc_" + skill.replace("-", "_"), path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, os.path.dirname(path))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            spec.loader.exec_module(mod)
    except Exception as exc:  # an engine that will not import cannot be asked anything
        return ["%s/%s: could not be imported to check its documented examples (%s)"
                % (skill, script, exc)], 0, False
    finally:
        sys.path.remove(os.path.dirname(path))
    build = getattr(mod, "build_parser", None)
    if build is None:
        return [], 0, False
    problems, n = [], 0
    for doc, line, argv in doc_examples(repo, skill, script):
        n += 1
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                build().parse_args(argv)
        except SystemExit as exc:
            if exc.code:
                why = (err.getvalue().strip().splitlines() or ["refused"])[-1]
                problems.append("%s: the documented example `%s` is refused by the engine: %s"
                                % (doc, line[:120], why))
    return problems, n, True


def run(repo: str, engines=ENGINES):
    """Returns (problems, counts). Every engine is reported, green or not."""
    problems, rows = [], []
    total_cmds = 0
    total_examples = argparse_read = 0
    for skill, script, help_from in engines:
        path = os.path.join(repo, "skills", skill, "scripts", script)
        if not os.path.isfile(path):
            problems.append("%s/%s: not on disk. The registry names an engine that has moved "
                            "or been renamed; a check that skips it is a check that stopped "
                            "looking." % (skill, script))
            continue
        source = open(path, encoding="utf-8").read()
        cmds = {c for c in commands_of(source) if c not in _NOT_USER_FACING}
        if not cmds:
            problems.append("%s/%s: parsed to ZERO commands. Either the engine changed idiom "
                            "or this parser stopped working — and a checker that tests nothing "
                            "reports success, which is the defect this file exists for."
                            % (skill, script))
            continue
        total_cmds += len(cmds)

        # (a) HELP. Only meaningful where the help text is hand-maintained prose.
        missing_help = set()
        if help_from == "docstring":
            doc = ast.get_docstring(ast.parse(source)) or ""
            if not doc.strip():
                problems.append("%s/%s: declared `docstring` help and has no module docstring, "
                                "so `--help` prints nothing." % (skill, script))
            missing_help = {c for c in cmds if not _mentions(doc, c)}
            if missing_help:
                problems.append(
                    "%s/%s: `--help` prints the module docstring and does not name %s. The "
                    "command exists and a user at the terminal cannot discover it."
                    % (skill, script, ", ".join(sorted(missing_help))))

        # (b) DOCS. Everywhere, because every engine has a SKILL.md.
        text = docs_text(repo, skill)
        if not text.strip():
            problems.append("%s: no SKILL.md or references/*.md read. The documentation half "
                            "of this check tested nothing." % skill)
            continue
        missing_docs = {c for c in cmds if not _mentions(text, c)}
        if missing_docs:
            problems.append(
                "%s: %s accepted by the engine and named in no shipped document — not "
                "SKILL.md, not references/*.md."
                % (skill, ", ".join(sorted(missing_docs))))
        rows.append((skill, script, len(cmds), help_from,
                     len(missing_help), len(missing_docs)))

        # (c) EXAMPLES (BL-297). Argparse engines only: they have a parser to ask.
        if help_from == "argparse":
            ex_problems, n, had_parser = example_problems(repo, skill, script)
            problems.extend(ex_problems)
            total_examples += n
            argparse_read += 1 if had_parser else 0

    if not rows and not problems:
        problems.append("no engines were read at all; the registry or the tree has moved.")
    if argparse_read and not total_examples:
        problems.append("%d argparse engine(s) read and ZERO documented examples parsed. The "
                        "example half of this check tested nothing." % argparse_read)
    return problems, {"engines": len(rows), "commands": total_cmds,
                      "examples": total_examples}


def self_test() -> int:
    """Both directions, on synthetic engines — a guard never seen to fail is not known to work."""
    import shutil
    import tempfile

    results = []

    def case(label, cond):
        results.append((bool(cond), label))

    def tree(cmds, doc_cmds, skill_cmds, help_from="docstring", refs_cmds=()):
        root = tempfile.mkdtemp()
        d = os.path.join(root, "skills", "probe", "scripts")
        os.makedirs(d)
        body = ['"""probe engine.\n\nSubcommands:\n']
        body += ["  %s   does a thing\n" % c for c in doc_cmds]
        body += ['"""\n']
        if help_from == "docstring":
            body.append("COMMANDS = {%s}\n"
                        % ", ".join('"%s": None' % c for c in cmds))
        else:
            body.append("def build():\n")
            for c in cmds:
                body.append('    sub.add_parser("%s")\n' % c)
        open(os.path.join(d, "e.py"), "w", encoding="utf-8").write("".join(body))
        sk = os.path.join(root, "skills", "probe")
        open(os.path.join(sk, "SKILL.md"), "w", encoding="utf-8").write(
            "# probe\n" + "\n".join("`%s` does a thing" % c for c in skill_cmds) + "\n")
        if refs_cmds:
            os.makedirs(os.path.join(sk, "references"))
            open(os.path.join(sk, "references", "r.md"), "w", encoding="utf-8").write(
                "\n".join("`%s` in depth" % c for c in refs_cmds) + "\n")
        return root

    def probes(root, help_from="docstring"):
        return run(root, engines=(("probe", "e.py", help_from),))[0]

    r = tree(["add", "remove"], ["add", "remove"], ["add", "remove"])
    case("an engine whose commands appear in help and in SKILL.md passes", not probes(r))
    shutil.rmtree(r, ignore_errors=True)

    r = tree(["add", "remove"], ["add"], ["add", "remove"])
    p = probes(r)
    case("a command missing from the docstring fails, naming it",
         len(p) == 1 and "remove" in p[0] and "--help" in p[0])
    shutil.rmtree(r, ignore_errors=True)

    r = tree(["add", "remove"], ["add", "remove"], ["add"])
    p = probes(r)
    case("a command named in no document fails, naming it",
         len(p) == 1 and "remove" in p[0] and "no shipped document" in p[0])
    shutil.rmtree(r, ignore_errors=True)

    # Q1's decision, executed: references/ counts as documentation.
    r = tree(["add", "remove"], ["add", "remove"], ["add"], refs_cmds=["remove"])
    case("...and a command documented under references/ counts as documented",
         not probes(r))
    shutil.rmtree(r, ignore_errors=True)

    # The hyphen boundary. `add` must not launder `add-theme`, which is the shape every real
    # undocumented command in this repo had.
    r = tree(["add", "add-theme"], ["add"], ["add"])
    p = probes(r)
    case("`add` in the docs does not launder `add-theme`",
         len(p) == 2 and all("add-theme" in x for x in p))
    shutil.rmtree(r, ignore_errors=True)

    # argparse engines: help is generated, so (a) is not asserted — and saying so is the point.
    r = tree(["add", "remove"], ["add"], ["add", "remove"], help_from="argparse")
    case("an argparse engine is not judged on its docstring — its help cannot drift",
         not probes(r, help_from="argparse"))
    shutil.rmtree(r, ignore_errors=True)

    # ANTI-VACUITY, both ways.
    r = tree([], ["add"], ["add"])
    p = probes(r)
    case("an engine parsed to ZERO commands fails rather than passing vacuously",
         len(p) == 1 and "ZERO commands" in p[0])
    shutil.rmtree(r, ignore_errors=True)

    r = tree(["add"], ["add"], ["add"])
    os.remove(os.path.join(r, "skills", "probe", "scripts", "e.py"))
    p = probes(r)
    case("a registry entry naming an engine that is not on disk fails",
         len(p) == 1 and "not on disk" in p[0])
    shutil.rmtree(r, ignore_errors=True)

    r = tree(["add"], ["add"], ["add"])
    os.remove(os.path.join(r, "skills", "probe", "SKILL.md"))
    p = probes(r)
    case("an engine with no documentation at all fails rather than passing",
         len(p) == 1 and "tested nothing" in p[0])
    shutil.rmtree(r, ignore_errors=True)

    case("an empty registry fails — no engines read is not a clean run",
         run(_REPO, engines=())[0])

    # BL-297: a documented example the engine's own parser refuses fails, naming the line —
    # and a correct one passes, so the check is seen to discriminate.
    def argparse_probe(example):
        root = tempfile.mkdtemp()
        d = os.path.join(root, "skills", "probe", "scripts")
        os.makedirs(d)
        open(os.path.join(d, "e.py"), "w", encoding="utf-8").write(
            "import argparse\n"
            "def build_parser():\n"
            "    p = argparse.ArgumentParser(prog='e.py')\n"
            "    sub = p.add_subparsers(dest='cmd', required=True)\n"
            "    s = sub.add_parser('set-scale')\n"
            "    s.add_argument('store')\n"
            "    s.add_argument('--levels', required=True)\n"
            "    return p\n")
        open(os.path.join(root, "skills", "probe", "SKILL.md"), "w", encoding="utf-8").write(
            "# probe\n`set-scale` sets it.\n\n```bash\npython3 scripts/e.py %s\n```\n"
            % example)
        return root

    r = argparse_probe("set-scale a.vnd --levels low moderate high --by CISO")
    p = probes(r, help_from="argparse")
    case("a documented example the parser refuses fails, quoting the refusal",
         len(p) == 1 and "refused by the engine" in p[0] and "--by" in p[0])
    shutil.rmtree(r, ignore_errors=True)

    r = argparse_probe("set-scale a.vnd --levels low,moderate,high")
    case("...and the corrected example passes", not probes(r, help_from="argparse"))
    shutil.rmtree(r, ignore_errors=True)

    r = argparse_probe("set-scale <store.vnd> --levels low,moderate,high")
    case("a template line with a placeholder is skipped, and zero examples parsed fails",
         any("ZERO documented examples" in x for x in probes(r, help_from="argparse")))
    shutil.rmtree(r, ignore_errors=True)

    for ok, label in results:
        print("  %-4s %s" % ("ok" if ok else "FAIL", label))
    bad = [r for r in results if not r[0]]
    print("\ncheck-commands self-test: %d/%d checks passed"
          % (len(results) - len(bad), len(results)))
    return 1 if bad else 0


def main(argv) -> int:
    if "--self-test" in argv:
        return self_test()
    repo = argv[1] if len(argv) > 1 else _REPO
    problems, counts = run(repo)
    if problems:
        print("ERROR: commands and examples the docs get wrong (CAC-CD-1):")
        for p in problems:
            print("  " + p)
        print("       Every command an engine accepts is a command a reader must be able to "
              "find. Document it, or remove it.")
        return 1
    print("check-commands (CAC-CD-1): %d engine(s), %d command(s), each named in the help "
          "surface and in a shipped document; %d documented example(s) accepted by their "
          "engine's parser." % (counts["engines"], counts["commands"], counts["examples"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
