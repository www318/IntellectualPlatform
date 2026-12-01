# Upstream attribution

IPX includes a compact adaptation of the `diagram-design` Agent Skill by Cathryn Lavery:

- Repository: https://github.com/cathrynlavery/diagram-design
- Upstream revision inspected: `795eec47fd376e5dda0b9e056a49520060cd2f13`
- Upstream skill version: 2.6
- License: MIT (see `LICENSE`)

IPX's skill engine stores a short prompt body and injects at most 6,000 characters into an answer. This local skill therefore distills the design workflow for IPX's tenant-managed skill system; it does not contain the upstream references, templates, scripts, commands, examples, or all 52 diagram-type specifications.

To use the complete upstream plugin (including import/export commands and its full references), follow the current host-specific instructions in the [upstream README](https://github.com/cathrynlavery/diagram-design#install). For Codex, the upstream currently documents:

```text
codex plugin marketplace add cathrynlavery/diagram-design
codex plugin add diagram-design@diagram-design
```

Do not modify upstream files and present them as an official release. Update the revision and this notice when refreshing the adaptation.
