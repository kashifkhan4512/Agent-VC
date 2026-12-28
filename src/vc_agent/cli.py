"""Command line. Run `vc --help`."""

from __future__ import annotations

import os
import sqlite3
import webbrowser
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Timer
from typing import Annotated

import typer

from . import demo as demo_data
from . import pipelines, storage
from .analysis import factcheck
from .analysis import screen as screening
from .core import db, repo
from .core.config import data_dir, demo_mode, set_mode
from .ingest.parse import ParseError
from .ingest.service import read_again
from .llm import gateway
from .portfolio.service import all_holdings
from .web import auth

app = typer.Typer(
    help="Venture investment agent. It prepares decisions; you make them.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
Name = Annotated[str, typer.Argument(help="Company name")]


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    con = db.connect()
    try:
        yield con
    except (repo.NotFoundError, ParseError, ValueError) as exc:
        typer.secho(str(exc), fg="red", err=True)
        raise typer.Exit(1) from exc
    finally:
        con.close()


@app.command()
def demo(
    ready: Annotated[bool, typer.Option(help="Also scan the inbox and build one memo")] = False,
    serve_app: Annotated[bool, typer.Option("--serve/--no-serve", help="Start the web app afterwards")] = True,
) -> None:
    """Load the synthetic demo and open the app."""
    demo_data.reset()
    if ready:
        with session() as con:
            demo_data.load_ready(con)
    typer.echo(f"Demo data loaded in {data_dir()}")
    if serve_app:
        serve()


@app.command()
def serve(port: int = 8765, browser: bool = True) -> None:
    """Start the web app on this computer only."""
    import uvicorn

    url = f"http://127.0.0.1:{port}"
    typer.echo(f"VC agent is running at {url}  (press Ctrl+C to stop)")
    if browser:
        Timer(1.5, webbrowser.open, (url,)).start()
    try:
        uvicorn.run("vc_agent.web.app:app", host="127.0.0.1", port=port, log_level="critical")
    except SystemExit:
        typer.echo(
            "VC agent is already open in another window, so this one is not needed. Your browser shows that one."
        )


@app.command()
def host(port: int = 8765, address: str = "0.0.0.0") -> None:  # noqa: S104 - a container must listen on its own network
    """Run on your own server, behind HTTPS. Refuses to start without a password and a host name."""
    import uvicorn

    if not auth.on() or not auth.hosts():
        typer.secho(
            "Set VC_PASSWORD_HASH (make it with: vc password) and VC_HOSTS first. See docs/HOSTING.md.",
            fg="red",
            err=True,
        )
        raise typer.Exit(1)
    set_mode(live=True)
    uvicorn.run(
        "vc_agent.web.app:app",
        host=address,
        port=port,
        log_level="warning",
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("VC_PROXY", "127.0.0.1"),
    )


@app.command()
def start() -> None:
    """Open your own workspace, with your own emails and decks. Nothing is reset."""
    set_mode(live=True)
    typer.echo(f"Your data is kept in {data_dir()}")
    serve()


@app.command("scan-inbox")
def scan_inbox() -> None:
    """Read new .eml files in the inbox folder and screen the companies."""
    with session() as con:
        r = pipelines.scan_inbox(con)
        typer.echo(f"{r.new} new, {r.skipped} already processed, {len(r.screened)} screened")
        for p in r.problems:
            typer.secho(f"  needs you: {p}", fg="yellow")
        _print_pipeline(con)


@app.command()
def pipeline() -> None:
    """Show the ranked pipeline."""
    with session() as con:
        _print_pipeline(con)


def _print_pipeline(con: sqlite3.Connection) -> None:
    for i, r in enumerate(pipelines.pipeline(con), 1):
        typer.echo(
            f"{i:>2}. {r['brand_name']:<16} {r['recommendation'].replace('_', ' '):<13} {r['score_low']:.2f} to {r['score_high']:.2f}  {r['reasons'][0][:90]}"
        )


@app.command()
def screen(file: Annotated[Path, typer.Argument(exists=True, dir_okay=False)]) -> None:
    """Screen one deck."""
    with session() as con:
        result, s = pipelines.screen_file(con, file.name, file.read_bytes())
        typer.secho(f"{s.name}: {s.recommendation.replace('_', ' ')}  score {s.low} to {s.high}", bold=True)
        for text in [*s.gates, *s.banners, *s.warnings]:
            typer.secho(f"  ! {text}", fg="yellow")
        for title, items in (("Reasons", s.reasons), ("Would change this", [s.change_my_mind]), ("Ask", s.questions)):
            typer.echo(f"{title}:")
            for item in items:
                typer.echo(f"  - {item}")
        typer.echo(f"{result.claim_count} facts stored")


@app.command()
def diligence(name: Name) -> None:
    """Show beliefs and red flags for a company."""
    with session() as con:
        p = pipelines.run_diligence(con, repo.find_company(con, name)["id"])
        for b in p.beliefs:
            typer.echo(f"[{b['verdict']:<7}] {b['statement']}")
        for f in p.flags:
            typer.echo(f"  {f.rank:>2}/25  {f.description}")


@app.command()
def memo(name: Name) -> None:
    """Build the Excel model and the PowerPoint memo."""
    with session() as con:
        m = pipelines.build_memo(con, repo.find_company(con, name)["id"])
        typer.secho(f"{m['decision']['word']}  weighted MOIC {m['decision']['moic_w']:.1f}x", bold=True)
        typer.echo(
            f"{m['model_checks']} model checks passed, {m['traced']} figures traced\n{m['xlsx_path']}\n{m['pptx_path']}"
        )


@app.command()
def challenge(name: Name) -> None:
    """Argue against the deal."""
    with session() as con:
        c = pipelines.run_challenge(con, repo.find_company(con, name)["id"])
        typer.secho(f"Survives: {c.survives}", bold=True)
        for text in [*c.bear, *(f"{b.name}: {b.text}" for b in c.breaks)]:
            typer.echo(f"  - {text}")


@app.command()
def portfolio() -> None:
    """Show portfolio ratings and alerts."""
    with session() as con:
        for h in all_holdings(con):
            typer.echo(f"{h.rating:<6} {h.name:<14} {'; '.join(t for _, t in h.alerts) or 'No alerts'}")


facts_app = typer.Typer(help="Check market claims against public sources.", no_args_is_help=True)
app.add_typer(facts_app, name="facts")


@facts_app.command("todo")
def facts_todo(demo_data_only: Annotated[bool, typer.Option("--demo", help="Use the demo workspace")] = False) -> None:
    """List claims with no source yet, as public questions without any company name."""
    set_mode(live=not demo_data_only)
    with session() as con:
        count = 0
        for c in repo.rows(con, "SELECT id, brand_name FROM companies WHERE archived=0"):
            for x in factcheck.check(con, c["id"]):
                if x.verdict == "UNCHECKED":
                    count += 1
                    typer.echo(f"{x.claim['id']}\t{x.claim['unit']}\t{factcheck.question(x.claim, c['brand_name'])}")
        typer.echo(f"{count} claims need a source")


@facts_app.command("add")
def facts_add(
    claim: int,
    value: float,
    unit: Annotated[str, typer.Argument(help="USD_M, INR_CR, COUNT or CAGR")],
    publisher: str,
    url: str,
    year: Annotated[int | None, typer.Option()] = None,
    note: Annotated[str, typer.Option()] = "",
    demo_data_only: Annotated[bool, typer.Option("--demo")] = False,
) -> None:
    """Attach one public source to a claim."""
    set_mode(live=not demo_data_only)
    with session() as con:
        factcheck.add_benchmark(con, claim, value, unit, year, publisher, url, note, "Claude Code research")
        typer.echo("Saved")


@app.command("read-again")
def read_again_command() -> None:
    """Read every stored deck again with the current reader."""
    set_mode(live=True)
    with session() as con:
        for c in repo.rows(con, "SELECT id, brand_name FROM companies"):
            count = read_again(con, c["id"])
            screening.run_screen(con, c["id"])
            typer.echo(f"{c['brand_name']}: {count} facts")


@app.command()
def password() -> None:
    """Make a password hash for a hosted copy. Nothing is saved; put the line it prints in the server's .env file."""
    typed = typer.prompt("New password, 12 characters or more", hide_input=True, confirmation_prompt=True)
    typer.echo("VC_PASSWORD_HASH=" + auth.make_hash(typed))


@app.command()
def backup(target: Annotated[Path, typer.Argument(help="File to write, for example backups/vc-2026-12-22.db")]) -> None:
    """Copy the database safely while the app runs."""
    with session() as con:
        typer.echo(f"Saved {storage.backup(con, target)}")


@app.command()
def doctor() -> None:
    """Check the installation."""
    ready, note = gateway.status()
    typer.echo(f"Mode: {'demo' if demo_mode() else 'live'}\nData: {data_dir()}\nLocal model: {note}")
    with session() as con:
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        count = con.execute("SELECT count(*) FROM companies").fetchone()[0]
        typer.echo(f"Database: {ok}, {count} companies")
    if ready:
        typer.echo("The local model will add figures the built-in reader misses.")


if __name__ == "__main__":
    app()
