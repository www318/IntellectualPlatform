---
name: container-queries-for-components
title: Size components with container queries
description: Make components respond to their container width with container-type and @container rules.
tags: [css, container-queries, responsive, layout]
technologies: [css, html]
environments: [web]
applies_to: [*.css, *.scss, *.html]
---

# Size components with container queries

Container queries let a component respond to its container width instead of the viewport. Declare container-type: inline-size on the wrapper, optionally name it with container-name, then write @container rules in the component stylesheet. Units such as cqw and cqi resolve against the nearest query container, so spacing and type scale with the component rather than the screen.

Use it for reusable cards, sidebars and data tables that appear at several widths. Media queries still handle page-level layout and user preferences such as colour scheme.

Legacy approach: ResizeObserver scripts that add width classes, or duplicated component variants selected by media queries. Both couple the component to one page layout and drift as soon as the component moves. Migrate by adding container-type to the wrapper, replacing width-class logic with @container blocks, and deleting the observer.

## Fallback

Test support with CSS.supports for container-type. Without it, keep a media query baseline that covers the common widths, or set the same styles through a width class maintained by the layout. Do not keep a ResizeObserver as a permanent second path.
