"""The edit recipes are served as MCP prompts, and every tool they name exists (a renamed tool
would otherwise leave a recipe pointing at nothing)."""
from __future__ import annotations

import asyncio
import re

import kicad_mcp  # noqa: F401
from kicad_mcp import recipes
from kicad_mcp.app import mcp, now_names
from kicad_mcp.tool_profiles import tool_help


def test_every_recipe_is_a_prompt_with_its_steps():
    prompts = {p.name: p for p in asyncio.run(mcp.list_prompts())}
    for name, (what, steps) in recipes.RECIPES.items():
        assert name in prompts and prompts[name].description == what, name
        text = asyncio.run(mcp.get_prompt(name)).messages[0].content.text
        assert all(now_names(s) in text for s in steps) and "checkpoint" in text, name


def test_every_tool_a_recipe_names_exists():
    named = {m for _, steps in recipes.RECIPES.values() for s in steps for m in re.findall(r"`([a-z_.0-9]+)`", s)}
    assert len(named) > 15, named
    missing = []
    for ref in sorted(named):
        try:
            tool_help(ref)
        except ValueError as e:
            missing.append(f"{ref}: {e}")
    assert not missing, missing
