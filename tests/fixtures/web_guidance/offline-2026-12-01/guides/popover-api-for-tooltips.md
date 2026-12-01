---
name: popover-api-for-tooltips
title: Use the Popover API for tooltips and light dismiss
description: Build tooltips and transient panels on the native popover API with light dismiss and focus handling.
tags: [popover, tooltip, light-dismiss, anchor-positioning]
technologies: [html, css]
environments: [web]
applies_to: [*.html, *.css, *.tsx, *.jsx]
---

# Use the Popover API for tooltips and light dismiss

The popover attribute turns an element into a top-layer popup with light dismiss, Escape handling and focus management from the platform. Use popover="auto" for one-at-a-time popups, or popover="manual" when your own code controls visibility. Buttons connect with popovertarget; newer engines support commandfor with command="show-popover" and command="hide-popover".

A tooltip is a separate concern. A hover or focus hint should be short text, not an interactive panel, and should appear on focus as well as hover so keyboard users can read it. Anchor it to its trigger with CSS anchor positioning where supported.

Legacy approach: absolutely positioned divs toggled by mouseover handlers, plus the title attribute used as a pseudo-tooltip. Title text cannot be styled, ignores touch and is unreliable for screen readers. Migrate static hints to a popover referenced by aria-describedby; keep title only as a last resort.

## Fallback

Feature test popover support on the HTMLElement prototype. Without it, use a small controller that toggles a hidden attribute, closes on Escape and outside click, and restores focus to the trigger.
