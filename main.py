"""Interactive CLI: resume detection, Gate 1 (arc plan approval), Gate 2
(per-episode Writer -> Critic -> Human loop), and retroactive episode edits.
"""
from __future__ import annotations

import argparse
import sys
import time
import uuid

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

import config
import engine
from models import ArcBeat, EpisodeRecord, HumanDirective, StoryBible, StoryState, ThreadStatus

console = Console()


def _render_call_cost(result: engine.LLMCallResult) -> None:
    console.print(
        f"[dim]{result.model}: {result.prompt_tokens}+{result.completion_tokens} tok, "
        f"{result.latency_seconds:.2f}s, ~${result.estimated_cost_usd:.5f}[/dim]"
    )


def _render_arc_summary(story: StoryState) -> None:
    table = Table(title=f"Arc Plan Preview ({len(story.arc_plan)} episodes)")
    table.add_column("Ep")
    table.add_column("Act")
    table.add_column("Title")
    table.add_column("Core Conflict")
    preview = story.arc_plan[:10] + story.arc_plan[-3:] if len(story.arc_plan) > 13 else story.arc_plan
    for beat in preview:
        table.add_row(str(beat.episode_num), str(beat.act), beat.title, beat.core_conflict[:60])
    console.print(table)
    console.print(
        f"[dim]Showing {len(preview)} of {len(story.arc_plan)} beats. Opening cast: "
        f"{', '.join(story.story_bible.characters.keys()) or '(none)'}[/dim]"
    )


def _edit_beat(story: StoryState) -> None:
    ep_num = int(Prompt.ask("Episode number to edit"))
    beat = story.get_beat(ep_num)
    if not beat:
        console.print("[red]No such beat.[/red]")
        return
    beat.title = Prompt.ask("Title", default=beat.title)
    beat.core_conflict = Prompt.ask("Core conflict", default=beat.core_conflict)
    beat.cliffhanger_hook = Prompt.ask("Cliffhanger hook", default=beat.cliffhanger_hook)
    console.print("[green]Beat updated.[/green]")


def gate1_plan_and_approve(story: StoryState, auto_approve: bool) -> None:
    console.rule("[bold cyan]Gate 1: Arc Plan")
    with console.status("[bold green]Planning the 200-episode arc..."):
        arc_response, call_result = engine.plan_arc_node(story.premise)
    _render_call_cost(call_result)

    story.arc_plan = arc_response.beats
    story.story_bible = StoryBible(characters={c.name: c for c in arc_response.opening_characters})
    story.plot_threads = arc_response.opening_threads

    while True:
        _render_arc_summary(story)
        if auto_approve:
            break
        choice = Prompt.ask("[A]pprove arc / [E]dit a beat / [R]egenerate plan", choices=["A", "E", "R"], default="A")
        if choice == "A":
            break
        if choice == "E":
            _edit_beat(story)
        elif choice == "R":
            with console.status("[bold green]Re-planning..."):
                arc_response, call_result = engine.plan_arc_node(story.premise)
            _render_call_cost(call_result)
            story.arc_plan = arc_response.beats
            story.story_bible = StoryBible(characters={c.name: c for c in arc_response.opening_characters})
            story.plot_threads = arc_response.opening_threads

    story.arc_approved = True
    engine.save_state(story)
    console.print("[bold green]Arc approved and saved.[/bold green]")


def _render_draft_result(episode_num: int, result: engine.DraftResult) -> None:
    verdict = result.critic_verdict
    color = "green" if verdict.passed else "red"
    console.print(Panel(result.draft, title=f"Episode {episode_num} Draft ({result.word_count} words)", border_style=color))

    table = Table(title="Critic Report")
    table.add_column("Check")
    table.add_column("Result")
    table.add_row("Passed", "PASS" if verdict.passed else "FAIL")
    table.add_row("Word count OK", "yes" if verdict.word_count_ok else "no")
    table.add_row("Hook OK", "yes" if verdict.hook_ok else "no")
    table.add_row("Dead-character violations", "; ".join(verdict.dead_character_violations) or "none")
    table.add_row("Contradictions", "; ".join(verdict.contradiction_notes) or "none")
    table.add_row("Repetition violations", "; ".join(verdict.repetition_violations) or "none")
    table.add_row("Other issues", "; ".join(verdict.other_issues) or "none")
    console.print(table)

    for call in result.call_log:
        _render_call_cost(call)
    console.print(
        f"[bold]Retries used:[/bold] {result.retries_used}  "
        f"[bold]Total cost:[/bold] ${result.total_cost_usd:.5f}  "
        f"[bold]Total latency:[/bold] {result.total_latency_seconds:.2f}s"
    )


def _apply_reconciliation(story: StoryState, episode_num: int, content: str) -> str:
    output, call_result = engine.reconciler_node(
        episode_content=content,
        episode_num=episode_num,
        current_characters=list(story.story_bible.characters.values()),
        current_threads=story.plot_threads,
        previous_rolling_summary=story.rolling_summary,
    )
    _render_call_cost(call_result)
    for c in output.character_updates:
        story.story_bible.characters[c.name] = c
    story.plot_threads.extend(output.new_threads)
    for t in story.plot_threads:
        if t.id in output.resolved_thread_ids:
            t.status = ThreadStatus.RESOLVED
    story.rolling_summary = output.updated_rolling_summary
    return output.episode_summary


def _append_episode_markdown(ep: EpisodeRecord) -> None:
    config.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.EPISODES_MD_PATH, "a", encoding="utf-8") as f:
        f.write(f"\n\n## Episode {ep.episode_num}: {ep.title}\n\n{ep.content}\n")


def _approve_episode(story: StoryState, ep_num: int, beat: ArcBeat | None, content: str, word_count: int) -> None:
    with console.status("[bold green]Reconciling state..."):
        episode_summary = _apply_reconciliation(story, ep_num, content)
    record = EpisodeRecord(
        episode_num=ep_num,
        title=beat.title if beat else f"Episode {ep_num}",
        content=content,
        word_count=word_count,
        cliffhanger=beat.cliffhanger_hook if beat else "",
        summary=episode_summary,
    )
    story.completed_episodes.append(record)
    story.current_ep_index += 1
    _append_episode_markdown(record)
    engine.save_state(story)
    console.print(f"[bold green]Episode {ep_num} approved and saved.[/bold green]")


def _manual_edit_text() -> str:
    console.print("[yellow]Enter replacement text. End with a line containing only 'END'.[/yellow]")
    lines: list[str] = []
    while True:
        line = input()
        if line.strip() == "END":
            break
        lines.append(line)
    return "\n".join(lines).strip()


def gate2_episode_loop(story: StoryState, auto_approve: bool) -> None:
    console.rule("[bold cyan]Gate 2: Episode Writing Loop")
    while story.current_ep_index <= config.TOTAL_EPISODES:
        ep_num = story.current_ep_index
        beat = story.get_beat(ep_num)
        console.rule(f"[bold]Episode {ep_num}: {beat.title if beat else ''}")
        with console.status(f"[bold green]Writing episode {ep_num}..."):
            result = engine.run_writer_critic_loop(story, ep_num)
        _render_draft_result(ep_num, result)

        if auto_approve:
            _approve_episode(story, ep_num, beat, result.draft, result.word_count)
            if story.current_ep_index <= config.TOTAL_EPISODES:
                time.sleep(config.BATCH_DEMO_INTER_EPISODE_DELAY_SECONDS)
            continue

        while True:
            choice = Prompt.ask(
                "[A]pprove & Next / [R]ewrite with Feedback / [M]anual Edit / [Q]uit & Save",
                choices=["A", "R", "M", "Q"],
                default="A",
            )
            if choice == "A":
                _approve_episode(story, ep_num, beat, result.draft, result.word_count)
                break
            if choice == "R":
                feedback = Prompt.ask("Steering feedback (e.g. 'slow down romance', 'kill character X')")
                story.active_directives.append(
                    HumanDirective(id=str(uuid.uuid4()), text=feedback, issued_at_ep=ep_num)
                )
                with console.status("[bold green]Rewriting with feedback..."):
                    result = engine.run_writer_critic_loop(story, ep_num)
                _render_draft_result(ep_num, result)
                continue
            if choice == "M":
                manual_text = _manual_edit_text()
                _approve_episode(story, ep_num, beat, manual_text, len(manual_text.split()))
                break
            if choice == "Q":
                engine.save_state(story)
                console.print(f"[bold yellow]Saved. Resume anytime -- next episode is {story.current_ep_index}.[/bold yellow]")
                sys.exit(0)


def retroactive_edit_menu(story: StoryState) -> None:
    ep_num = int(Prompt.ask("Episode number to retroactively edit"))
    ep = story.get_episode(ep_num)
    if not ep:
        console.print("[red]No such completed episode.[/red]")
        return
    console.print(Panel(ep.content, title=f"Current Episode {ep_num}"))
    ep.content = _manual_edit_text()
    ep.word_count = len(ep.content.split())
    ep.human_notes = (ep.human_notes + " [retroactively edited]").strip()
    flagged = engine.flag_downstream_dirty(story, ep_num)
    engine.save_state(story)
    console.print(f"[bold yellow]Episode {ep_num} updated. Flagged DIRTY downstream: {flagged or 'none'}[/bold yellow]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Agentic Serial Story Writer")
    parser.add_argument(
        "--batch-demo", action="store_true", help="Auto-approve everything (no prompts) for fast scripted runs."
    )
    parser.add_argument("--premise", type=str, default=None, help="One-line story premise (only used for a new run).")
    args = parser.parse_args()

    console.print(Panel.fit("[bold magenta]Agentic Serial Story Writer[/bold magenta]", border_style="magenta"))

    story = engine.load_state()
    if story is not None:
        console.print(f"[bold]Resuming[/bold] existing story at episode {story.current_ep_index}.")
    else:
        premise = args.premise or Prompt.ask("Enter a one-line story premise")
        story = StoryState(premise=premise)

    if not story.arc_approved:
        gate1_plan_and_approve(story, auto_approve=args.batch_demo)
    else:
        console.print("[dim]Arc already approved, skipping Gate 1.[/dim]")

    if not args.batch_demo and story.completed_episodes:
        if Confirm.ask("Retroactively edit a past episode before continuing?", default=False):
            retroactive_edit_menu(story)

    gate2_episode_loop(story, auto_approve=args.batch_demo)
    console.print("[bold green]All episodes complete![/bold green]")


if __name__ == "__main__":
    main()
