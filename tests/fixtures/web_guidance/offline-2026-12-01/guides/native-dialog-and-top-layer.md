---
name: native-dialog-and-top-layer
title: Native dialog and the top layer
description: Use the native dialog element and top layer instead of hand-built modal overlays.
tags: [dialog, modal, top-layer, focus, accessibility]
technologies: [html, css, javascript]
environments: [web]
applies_to: [*.html, *.css, *.tsx, *.jsx]
---

# Native dialog and the top layer

Use the native dialog element for modal and non-modal overlays. showModal() moves it into the top layer, paints it above every stacking context, adds an inert backdrop styleable with ::backdrop, and traps focus without hand-written JavaScript.

A form with method="dialog" closes the dialog from its submit button and returns a value through the close event. Escape closes a modal dialog by default, and focus returns to the opener, so keyboard users keep their place.

For motion, prefer CSS. Pair @starting-style with allow-discrete transitions on display and overlay, and respect prefers-reduced-motion.

Legacy approach: a fixed-position div with role="dialog", manual focus loops, body scroll locking and a separate backdrop element. Such overlays usually break Tab order, ignore Escape and leave aria-hidden inconsistencies. Migrate by moving the markup into a dialog element and deleting the focus trap, backdrop and scroll-lock code.

## Fallback

Where dialog is unsupported, keep the same markup and add a small polyfill for showModal and close, or render a fixed container with role="dialog", aria-modal="true" and an explicit Tab loop.
