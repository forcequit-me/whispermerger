"""WhisperMerger from a terminal (#36). One command per action in actions.py, built from each
function's signature and docstring, so the CLI and the MCP server always offer the same things.

    whispermerger transcribe a.mov --names "Host,Guest" --language en --out ./subs
    whispermerger get-transcript <job id>
    whispermerger models            (alias of list-models)
    whispermerger start             (start the server and open the page; what Startup.bat runs)

Lists are comma-separated for options (--names "Host,Guest"); file paths are plain arguments.
A list of objects (run-batch --projects) is JSON text, or the path of a .json file holding it.
Progress goes to stderr; --json (before or after the command) prints machine-readable results on stdout.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import subprocess
import sys
import typing
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import actions  # noqa: E402
from app import serverlog  # noqa: E402

ALIASES = {"list-models": ["models"], "get-transcript": ["transcript"], "get-progress": ["progress"]}


def start() -> dict:
    """Start the server if it isn't running, wait until it answers, then open the page in the
    browser. Startup.bat runs this with no console; a failed start then says why in a message box."""
    try:
        actions.ensure_server()
    except Exception as e:
        if sys.stderr is None and os.name == "nt":       # no console to print to (pythonw.exe)
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"WhisperMerger didn't start: {e}.", "WhisperMerger", 0x10)
        raise
    url = f"http://localhost:{actions.PORT}"            # localhost, as before: the page keeps its saved state
    webbrowser.open(url)
    return {"url": url}


def _param_help(fn) -> dict[str, str]:
    """`name: text` lines in the docstring become each option's help (argparse reads % as a format)."""
    return {m[1]: m[2].replace("%", "%%") for m in re.finditer(r"^\s*(\w+): (.+)$", inspect.getdoc(fn) or "", re.M)}


def _base(tp):
    """Optional[X] -> X."""
    args = [a for a in typing.get_args(tp) if a is not type(None)]
    return args[0] if typing.get_origin(tp) is typing.Union or type(tp).__name__ == "UnionType" else tp


def _comma(item_type, keep_empty: bool = False):
    return lambda s: [item_type(x.strip()) for x in s.split(",") if keep_empty or x.strip()]


def _json(s: str):
    """JSON text, or the path of a file holding it (JSON is awkward to quote on a command line)."""
    p = Path(s)
    return json.loads(p.read_text("utf-8-sig") if p.is_file() else s)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="whispermerger", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true", help="print results as JSON (before or after the command)")
    sub = ap.add_subparsers(dest="command", required=True, metavar="command")
    for fn in [*actions.ACTIONS, start]:          # start is for a person, so not an MCP tool
        name = fn.__name__.replace("_", "-")
        doc = inspect.getdoc(fn) or ""
        p = sub.add_parser(name, aliases=ALIASES.get(name, []),
                           help=doc.split("\n\n")[0].replace("\n", " ").replace("%", "%%"),
                           description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
        hints, helps = typing.get_type_hints(fn), _param_help(fn)
        for pname, prm in inspect.signature(fn).parameters.items():
            tp, flag = _base(hints[pname]), "--" + pname.replace("_", "-")
            is_list = typing.get_origin(tp) is list
            item = typing.get_args(tp)[0] if is_list else tp
            required = prm.default is inspect.Parameter.empty
            h = helps.get(pname)
            if required:
                p.add_argument(pname, nargs="*" if is_list else None, type=item, help=h)
            elif tp is bool:
                if prm.default:
                    p.add_argument("--no-" + pname.replace("_", "-"), dest=pname, action="store_false", help=h)
                else:
                    p.add_argument(flag, dest=pname, action="store_true", help=h)
            else:
                p.add_argument(flag, dest=pname, type=_json if item is dict else
                               _comma(item, keep_empty=pname == "names") if is_list else item,   # ",Guest": track 2's name
                               default=prm.default,
                               help=(h or "") + (f" (default: {','.join(map(str, prm.default))})" if is_list and prm.default
                                                 else f" (default: {prm.default})" if prm.default is not None else ""))
        # SUPPRESS: when it isn't given after the command, it mustn't undo one given before it
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print results as JSON")
        p.set_defaults(_fn=fn)
    return ap


def _human(x, pad: str = "") -> None:
    if isinstance(x, dict) and isinstance(x.get("entries"), list) and "folder" in x:   # get-log: as the Log view copies it
        print(f"log files in {x['folder']}" + ("; older entries match too (raise --limit)" if x.get("more") else ""))
        for e in x["entries"]:
            print(serverlog.as_text(e))
        return
    if isinstance(x, dict) and isinstance(x.get("previews"), list):   # export --preview: each sample as written
        for k, p in enumerate(x["previews"]):
            print(("\n" if k else "") + f"{p['format'].upper()}: {p['from']}\n{p['sample']}")
        if x.get("note"):
            print(f"\nnote: {x['note']}")
        return
    if isinstance(x, dict) and "lines" in x and isinstance(x["lines"], list):   # a transcript
        for ln in x["lines"]:
            flags = f"  ({', '.join(ln['flags'])})" if ln.get("flags") else ""
            print(f"{ln['line']:>4}  [{actions._fmt_time(ln['start'])}] {ln['speaker']}: {ln['text']}{flags}")
        if x.get("language_warning"):
            print(f"warning: {x['language_warning']}", file=sys.stderr)
        return
    if isinstance(x, dict):
        for k, v in x.items():
            if isinstance(v, (dict, list)) and v:
                print(f"{pad}{k}:")
                _human(v, pad + "  ")
            else:
                print(f"{pad}{k}: {v}")
    elif isinstance(x, list):
        for v in x:
            if isinstance(v, dict):       # its plain values on one line, any list or object in it below
                print(pad + "- " + ", ".join(f"{k}={w}" for k, w in v.items() if not isinstance(w, (dict, list))))
                _human({k: w for k, w in v.items() if isinstance(w, (dict, list)) and w}, pad + "  ")
            else:
                print(f"{pad}- {v}")
    else:
        print(f"{pad}{x}")


def _interrupted(fn, args: dict) -> None:
    """Ctrl+C while a command waits for its run: the run carries on on the server (nothing cancels
    it), so say so on stderr, with its id and the commands that follow, cancel or finish it."""
    waits = args.get("wait") or (fn is actions.transcribe and args.get("out"))
    if fn not in (actions.transcribe, actions.run_batch, actions.run_benchmark) or not waits:
        return
    run, wm = actions.started, "whispermerger"
    if run is None:
        lines = ["Stopped before anything was started on the server."]
    elif run == "sent":
        lines = [f"Stopped while the server was being asked to start the run, so it may be running: {wm} status lists what is."]
    elif fn is actions.run_batch:
        lines = [f"Stopped waiting, but batch {run} is still running on the server; it writes each transcript as its file finishes.",
                 f"Follow it with: {wm} get-batch {run}    Cancel it with: {wm} cancel {run}"]
    else:
        what = "job" if fn is actions.transcribe else "benchmark"
        lines = [f"Stopped waiting, but {what} {run} is still running on the server"
                 + ("; its transcript files were not written." if args.get("out") else "."),
                 f"Follow it with: {wm} get-progress {run}    Cancel it with: {wm} cancel {run}"]
        if fn is actions.run_benchmark:
            lines.append(f"Once it is done, read the results with: {wm} get-benchmark {run}")
        elif args.get("out"):
            folder = subprocess.list2cmdline([str(Path(args["out"]).expanduser().resolve())])
            lines.append(f"Once it is done, write them with: {wm} export {run} --out {folder} --formats {','.join(args['formats'])}")
        else:
            lines.append(f"Once it is done, read it with: {wm} get-transcript {run}")
    print("\n".join(lines), file=sys.stderr, flush=True)


def main(argv=None) -> int:
    args = vars(build_parser().parse_args(argv))
    fn, as_json = args.pop("_fn"), args.pop("json")
    args.pop("command")
    for stream in (sys.stdout, sys.stderr):    # transcripts can be in any language, also through a pipe
        if stream:                             # None under pythonw.exe (Startup.bat)
            stream.reconfigure(encoding="utf-8")
    actions.progress_out = lambda m: print(m, file=sys.stderr, flush=True)
    actions.started = None
    try:
        result = actions.call(fn, args, "cli")
    except actions.ActionError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        _interrupted(fn, args)
        return 130
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        _human(result)
    # run-batch --wait whose batch ended with nothing written and a file failed (without --wait, or with a
    # question to answer first, it hasn't ended)
    return int(fn is actions.run_batch and result.get("status") in ("done", "canceled")
               and not result["done"] and result["failed"] > 0)


if __name__ == "__main__":
    sys.exit(main())
