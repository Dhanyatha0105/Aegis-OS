"""Aegis CLI entry point."""

import asyncio
import sys

import click


@click.command()
@click.argument("message", required=False, default=None)
@click.option("--config", "-c", default=None, help="Path to config file")
@click.option("--init", is_flag=True, help="Generate default config file at ~/.aegis/config.yaml")
@click.option("--voice", "-v", is_flag=True, help="Start with voice mode enabled")
@click.version_option(version="0.1.0", prog_name="aegis")
def main(message: str | None, config: str | None, init: bool, voice: bool):
    """🛡️ Aegis — AI Operating System Layer.

    Run without arguments for interactive mode.
    Pass a message for one-shot mode.

    Examples:
        aegis                         # Interactive mode
        aegis --voice                  # Interactive + voice mode
        aegis "what's my CPU usage"   # One-shot mode
        aegis --init                  # Generate config file
    """
    if init:
        from aegis.core.config import save_default_config
        path = save_default_config()
        click.echo(f"✅ Default config saved to: {path}")
        click.echo("Edit this file to customize Aegis settings.")
        return

    if message:
        # One-shot mode
        asyncio.run(_one_shot(message, config))
    else:
        # Interactive mode
        from aegis.ui.cli import interactive_loop
        asyncio.run(interactive_loop())


async def _one_shot(message: str, config_path: str | None):
    """Run a single command and exit."""
    from pathlib import Path
    from rich.console import Console
    from rich.markdown import Markdown

    from aegis.core.config import load_config
    from aegis.core.orchestrator import Orchestrator
    from aegis.core.guardian import ActionRequest, RiskLevel

    console = Console()
    cfg_path = Path(config_path) if config_path else None
    config = load_config(cfg_path)

    # Set up logging to file only
    import logging
    logging.basicConfig(
        level=logging.WARNING,
        handlers=[logging.FileHandler(config.get_logs_dir() / "aegis.log")],
    )

    orchestrator = Orchestrator(config)

    # In one-shot mode, auto-approve safe and low-risk actions
    def callback(action: ActionRequest, risk_level: RiskLevel) -> bool:
        if risk_level in (RiskLevel.SAFE, RiskLevel.LOW):
            return True
        console.print(f"[yellow]⚠️ Action requires approval: {action.description}[/yellow]")
        response = input("Allow? [y/N]: ").strip().lower()
        return response == "y"

    orchestrator.guardian.set_confirmation_callback(callback)

    try:
        response = await orchestrator.chat(message)
        console.print(Markdown(response))
    except Exception as e:
        console.print(f"[red]Error: {e}[/red]")
        sys.exit(1)
    finally:
        await orchestrator.shutdown()


if __name__ == "__main__":
    main()
