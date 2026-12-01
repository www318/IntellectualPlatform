---
name: image-loading-and-priority
title: Load images without layout shift
description: Reserve image space and control loading priority with width, height, loading, fetchpriority and srcset.
tags: [images, performance, lazy-loading, cls, lcp]
technologies: [html, css]
environments: [web]
applies_to: [*.html, *.tsx, *.jsx]
---

# Load images without layout shift

Give every image intrinsic dimensions with width and height attributes, or an aspect-ratio in CSS, so the browser reserves space before the file arrives. Add loading="lazy" to images below the fold, never to the largest above-the-fold image. Mark that hero with fetchpriority="high" and preload it when it is the largest contentful paint candidate. Use decoding="async" for non-critical images.

Serve responsive files with srcset and sizes so phones do not download desktop assets, keeping src as the fallback for older engines. Offer modern formats through picture with type hints, and keep a broadly supported format as the last source.

Legacy approach: JavaScript lazy-load libraries that swap a data attribute on scroll, and images without dimensions. They add a scroll listener, hide content from crawlers and cause layout shift. Migrate to the native loading attribute, delete the observer, and add width, height and srcset.

## Fallback

Feature detection is rarely required; engines that ignore loading and fetchpriority request every image eagerly. Keep width and height in all cases; they also help those engines avoid layout shift.
