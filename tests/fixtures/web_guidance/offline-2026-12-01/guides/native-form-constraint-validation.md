---
name: native-form-constraint-validation
title: Rely on native constraint validation
description: Validate forms with HTML attributes and the constraint validation API instead of custom regex handlers.
tags: [forms, validation, html, accessibility]
technologies: [html, javascript, css]
environments: [web]
applies_to: [*.html, *.tsx, *.jsx, *.js]
---

# Rely on native constraint validation

Native constraint validation is driven by attributes: required, min, max, step, minlength, maxlength, pattern and type. The browser blocks submission, focuses the first invalid control and shows a localised message. No JavaScript is needed for the common cases.

Style states with :user-invalid and :user-valid rather than :invalid, so errors appear after interaction rather than on first paint. Call reportValidity() to validate on demand and checkValidity() to query state without a popup, and setCustomValidity() for rules the attributes cannot express; clear it on input so the field can recover. Leave novalidate off unless you render every message.

Legacy approach: regex checks in submit handlers, custom error divs and duplicated messages. They miss paste, autofill and keyboard submission, and drift from the attributes. Migrate by moving rules into attributes, deleting the regex layer and styling :user-invalid.

## Fallback

If a browser lacks :user-invalid, combine :invalid with a touched class set on blur. Where custom messages are required, call setCustomValidity and render the message beside the field, keeping aria-describedby in sync.
