"""Publish the Financial Agents suite (issue #39): from the exports of `concierge.suite` to the tree and the menu fragment to copy into the takeout bucket.

    python3 -m concierge.publish EXPORT_DIR OUT_DIR [--prefix fintech/financial-agents] [--takeout CHECKOUT]

writes OUT_DIR/shapes/<prefix>/<shape>/{shapes.yaml, rewrite-manifest.yaml, jsonl/traces.jsonl, jsonl/logs.jsonl} for the nine shapes and
OUT_DIR/menu-items.fragment.yaml (one group, to paste into menu-items.yaml). The computed fields of shapes.yaml are those of the export; the prose comes from
concierge/suite_prose.yaml, so a rebuild gives the same text. Nothing is uploaded and no live menu is touched. With --takeout (a scratch checkout of
honeycombio/takeout-telemetry, not vendored here) the tree is checked with takeout's own `packer check` and `scripts/check-menu`.
"""
import argparse, os, re, shutil, subprocess, sys, tempfile
import yaml

from . import suite

PROSE_FILE = os.path.join(os.path.dirname(__file__), "suite_prose.yaml")
PROSE_FIELDS = ("name", "title", "source-environment", "purpose", "description")
GROUP_FIELDS = ("id", "title", "description")
KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DATA = {"traces": "traces.jsonl", "logs": "logs.jsonl"}


def load_prose(path=PROSE_FILE):
    """The prose file: `group` (id, title, description) and `shapes` (one entry per shape dir of the suite, with PROSE_FIELDS). Refuses a missing or empty
    field, a `TODO` anywhere, a name that is not kebab-case or not unique, and a shape that is not in the suite."""
    with open(path) as f:
        text = f.read()
    doc = yaml.safe_load(text)
    problems = ["the prose file still contains TODO"] * ("TODO" in text)
    for field in GROUP_FIELDS:
        if not str((doc.get("group") or {}).get(field, "")).strip():
            problems.append(f"group.{field} is empty")
    shapes = doc.get("shapes") or {}
    problems += [f"no prose for shape {s.dir}" for s in suite.SHAPES if s.dir not in shapes]
    problems += [f"prose for {d}, which is not a shape of the suite" for d in shapes if d not in {s.dir for s in suite.SHAPES}]
    for d, p in shapes.items():
        problems += [f"{d}: {field} is empty" for field in PROSE_FIELDS if not str(p.get(field, "")).strip()]
        if not KEBAB.match(str(p.get("name", ""))):
            problems.append(f"{d}: name must be kebab-case: {p.get('name')!r}")
    names = [p.get("name") for p in shapes.values()]
    problems += [f"shape name {n} is used twice" for n in set(names) if names.count(n) > 1]
    if problems:
        raise SystemExit("The prose file is not ready:\n  " + "\n  ".join(problems))
    return doc


def build_shape(src, dest, shape, prose):
    """Write one shape's directory `dest` from its export `src`. The computed fields are the export's; the prose, `exclusive` and the `jsonl/` file names are the
    suite's. Returns the manifest row: (dir, events, largest line, bytes)."""
    with open(os.path.join(src, "shapes.yaml")) as f:
        old = yaml.safe_load(f)["replay-shape"]
    new = {k: prose[k] for k in ("name", "title", "source-environment")} | {"available": True}
    if shape.exclusive:
        new["exclusive"] = True
    new |= {k: prose[k] for k in ("purpose", "description")}
    new |= {k: old[k] for k in ("signals", "format", "start-time", "end-time", "duration", "total-events", "event-breakdown", "services")}
    new["files"] = [{"name": f"jsonl/{DATA[e['signal']]}", "signal": e["signal"]} for e in old["files"]]
    new["provenance"] = old["provenance"]
    text = yaml.safe_dump({"replay-shape": new}, sort_keys=False, indent=4, width=10**9, allow_unicode=True)
    os.makedirs(os.path.join(dest, "jsonl"), exist_ok=True)
    largest = size = 0
    for name in DATA.values():
        shutil.copyfile(os.path.join(src, name), os.path.join(dest, "jsonl", name))
        with open(os.path.join(dest, "jsonl", name)) as f:
            largest = max(largest, max(len(line.rstrip("\n")) for line in f))
        size += os.path.getsize(os.path.join(dest, "jsonl", name))
    shutil.copyfile(os.path.join(src, "rewrite-manifest.yaml"), os.path.join(dest, "rewrite-manifest.yaml"))
    with open(os.path.join(dest, "shapes.yaml"), "w") as f:
        f.write(text)
    return old["total-events"], largest, size


def fragment(group, prefix):
    """The menu group, to paste under `groups:` of menu-items.yaml (shape directories relative to shapes/, the exclusive one first)."""
    lines = [f"- id: {group['id']}", f"  title: {yaml.safe_dump(group['title'], width=10**9).splitlines()[0]}",
             f"  description: {yaml.safe_dump(group['description'], width=10**9).splitlines()[0]}", "  shapes:"]
    lines += [f"  - {prefix}/{s.dir}" + ("          # exclusive: cannot be ordered with the others" if s.exclusive else "") for s in suite.SHAPES]
    return "\n".join(lines) + "\n"


def check_exclusive(shapes_dir, prefix):
    """The group has exactly one exclusive shape, the all-stories one, and no single-story shape is exclusive."""
    flags = {}
    for s in suite.SHAPES:
        with open(os.path.join(shapes_dir, prefix, s.dir, "shapes.yaml")) as f:
            flags[s.dir] = bool(yaml.safe_load(f)["replay-shape"].get("exclusive"))
    if [d for d, x in flags.items() if x] != ["all-stories"]:
        raise SystemExit(f"The exclusive rule is broken: exclusive shapes are {[d for d, x in flags.items() if x]}, expected only ['all-stories'].")


def check_takeout(tree, prefix, takeout):
    """takeout's own gates on the tree, run from a scratch checkout of takeout-telemetry: `packer check` on every shape, and `scripts/check-menu --files` on a menu that
    holds the fragment. The packer's gate wants plain file names, so it sees a copy of each shape with `jsonl/` taken off the names (the data files are linked, not copied)."""
    shapes = os.path.join(tree, "shapes")
    with tempfile.TemporaryDirectory() as scratch:
        for s in suite.SHAPES:
            src = os.path.join(shapes, prefix, s.dir)
            out = os.path.join(scratch, s.dir, "out")
            os.makedirs(out)
            for name in DATA.values():
                os.symlink(os.path.abspath(os.path.join(src, "jsonl", name)), os.path.join(out, name))
            with open(os.path.join(src, "shapes.yaml")) as f, open(os.path.join(out, "shapes.yaml"), "w") as g:
                g.write(f.read().replace("jsonl/", ""))
            r = subprocess.run([sys.executable, "-m", "packer", "check", "--workdir", os.path.join(scratch, s.dir)], cwd=os.path.join(takeout, "src", "packer"),
                               capture_output=True, text=True)
            print(f"  packer check {s.dir}: {(r.stdout + r.stderr).strip().splitlines()[-1] if (r.stdout + r.stderr).strip() else r.returncode}")
            if r.returncode:
                raise SystemExit(r.stdout + r.stderr)
        menu = os.path.join(scratch, "menu", "menu-items.yaml")   # next to the shapes, as in the bucket
        os.makedirs(os.path.dirname(menu))
        os.symlink(os.path.abspath(os.path.join(shapes, prefix.split("/")[0])), os.path.join(scratch, "menu", prefix.split("/")[0]))
        with open(os.path.join(tree, "menu-items.fragment.yaml")) as f, open(menu, "w") as g:
            g.write("groups:\n" + f.read())
        r = subprocess.run([os.path.join(takeout, "scripts", "check-menu"), menu, "--files"], capture_output=True, text=True)
        print("  scripts/check-menu --files:\n    " + (r.stdout + r.stderr).strip().replace("\n", "\n    "))
        if r.returncode:
            raise SystemExit("check-menu refused the menu")


def publish(export_dir, out_dir, prefix="fintech/financial-agents", takeout=None):
    """Build the tree and the fragment in out_dir and check them. Returns the manifest rows."""
    prose = load_prose()
    tree = os.fspath(out_dir)
    if os.path.exists(os.path.join(tree, "shapes")) or os.path.exists(os.path.join(tree, "menu-items.fragment.yaml")):
        raise SystemExit(f"{tree} already holds a published tree. Use another directory.")
    rows = {}
    for s in suite.SHAPES:
        src = suite.export_dir(export_dir, s)
        if not os.path.isfile(os.path.join(src, "shapes.yaml")):
            raise SystemExit(f"No export of {s.dir} at {src}. Run: python3 -m concierge.suite export {export_dir}")
    for s in suite.SHAPES:
        rows[s.dir] = build_shape(suite.export_dir(export_dir, s), os.path.join(tree, "shapes", prefix, s.dir), s, prose["shapes"][s.dir])
    with open(os.path.join(tree, "menu-items.fragment.yaml"), "w") as f:
        f.write(fragment(prose["group"], prefix))
    check_exclusive(os.path.join(tree, "shapes"), prefix)
    print(f"{'directory':<44}{'events (order cost)':>20}{'largest line':>14}{'size':>12}")
    for d, (events, largest, size) in rows.items():
        print(f"{prefix + '/' + d:<44}{events:>20,}{largest:>14,}{size / 1e6:>10.1f} MB")
    print(f"{'total':<44}{sum(r[0] for r in rows.values()):>20,}{max(r[1] for r in rows.values()):>14,}{sum(r[2] for r in rows.values()) / 1e6:>10.1f} MB")
    print("exclusive rule: only all-stories is exclusive")
    if takeout:
        print("takeout checks:")
        check_takeout(tree, prefix, os.fspath(takeout))
    else:
        print("takeout checks skipped (pass --takeout CHECKOUT)")
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m concierge.publish", description=__doc__.split("\n")[0])
    ap.add_argument("export_dir", help="the directory given to `python3 -m concierge.suite export`")
    ap.add_argument("out_dir", help="where the tree (shapes/...) and menu-items.fragment.yaml are written; it must not hold a published tree yet")
    ap.add_argument("--prefix", default="fintech/financial-agents", help="the path of the nine directories under shapes/ in the bucket (default %(default)s)")
    ap.add_argument("--takeout", help="a scratch checkout of honeycombio/takeout-telemetry: run its packer check and scripts/check-menu on the result")
    a = ap.parse_args(argv)
    publish(a.export_dir, a.out_dir, a.prefix, a.takeout)


if __name__ == "__main__":
    main()
