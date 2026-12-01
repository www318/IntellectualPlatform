---
name: focus-and-keyboard-accessibility
title: Keep focus visible and keyboard paths complete
description: Use native controls, focus-visible styling and inert backgrounds so every action works from the keyboard.
tags: [accessibility, focus, keyboard, aria, inert]
technologies: [html, css, javascript]
environments: [web]
applies_to: [*.html, *.tsx, *.jsx, *.css]
---

# Keep focus visible and keyboard paths complete

Every interactive element must be reachable and operable from the keyboard. Prefer real controls: button, a with href, input and select, which provide Enter and Space handling and roles for free. Add tabindex="0" and key handlers to a div only when no native element fits.

Never remove the focus indicator. Use :focus-visible for a keyboard-only ring and keep a high-contrast outline of at least two pixels. Use inert to make background content non-interactive while a modal is open instead of intercepting Tab with scripts.

Provide a skip link as the first focusable element, keep DOM order matching visual order, and label every control. Dialog and popover already move focus and restore it on close.

Legacy approach: outline removal plus a custom focus class, or a keydown handler that loops Tab inside an overlay. Both break under assistive technology. Migrate by restoring the outline, replacing the Tab loop with inert plus dialog, and testing with Tab, Shift+Tab and Escape.

## Fallback

When inert is unavailable, hide background content with the hidden attribute or unload it, and keep the dialog implementation's focus handling.
