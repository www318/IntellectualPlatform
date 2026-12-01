---
name: view-transitions-for-navigation
title: Animate route changes with View Transitions
description: Use the View Transitions API for same-document and cross-document navigation animations.
tags: [view-transitions, animation, navigation, motion]
technologies: [javascript, css, html]
environments: [web]
applies_to: [*.js, *.ts, *.tsx, *.css]
---

# Animate route changes with View Transitions

document.startViewTransition wraps a DOM update, captures before and after snapshots, and animates between them. Assign view-transition-name to elements that should morph independently, such as a hero image or card title, and style the generated pseudo-elements (::view-transition-old and ::view-transition-new) with CSS animation properties.

Cross-document transitions need no single page app: add the @view-transition at-rule with navigation: auto to both documents. Multi-page sites keep working without a client router.

Wrap large or long motion in a prefers-reduced-motion query and fall back to an instant swap. Keep transitions short, roughly 200 to 400 milliseconds, and avoid animating text being read.

Legacy approach: routers replaying enter and leave animations with timers, or CSS class toggles racing async data. They flash intermediate states and desynchronise on slow networks. Migrate by calling startViewTransition around the state update and deleting the timer code.

## Fallback

Feature detect document.startViewTransition. When absent, apply the DOM update directly; the page still changes, just without animation.
