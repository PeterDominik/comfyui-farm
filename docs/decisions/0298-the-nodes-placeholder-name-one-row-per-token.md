# 0298. The node's placeholder name is one row per token

Date: 2026-12-10. Status: accepted.

## Context

Houdini's AI Farm node names a placeholder's publish with one Publish field (decisions 0233 and 0290). Rodeo's
PlaceholderRdo, which artists know from Nuke, names it with one menu per token of the type's naming template, each
menu listing what the context has published given the tokens picked before it. Peter, 10 December, on the A3
boards: every publish type, geometry and caches too, gets those full rows, one menu per name token. The panel has
them (decision 0297), from the farm's menus (decision 0293). The node runs inside Rodeo's Houdini, where the
pipeline answers the same questions itself.

The boards also gave a path on an input of one image a Frame row, which the panel has and the farm reads (decision
0296), and the panel's Create node handed the node a placeholder as its path.

## Decision

- **Picking a Type puts one row per token of its naming template after it**, from the pipeline's flow
  (`rdo_flow.PublishFlow`: template, tokens, mandatory tokens). The flow is kept on the node in a hidden row, so
  the rows and the name don't depend on asking the pipeline again.
- **Each token's menu is PlaceholderRdo's cascade**: the token's values among the type's publishes in the input's
  context (`getPublishes`, then each publish's `getTokenValues()`) that have the tokens picked before it. A value
  can still be typed, for a publish that doesn't exist yet.
- **The name is the template filled in.** A token left empty is its default (`defPart`); a mandatory token left
  empty stops the submit, naming it. With no token picked and Version From the job above, the node takes whatever
  the slapcomp above publishes, as an empty Publish field did (decision 0237).
- **A type no flow names keeps the Publish field**, and so do a Houdini without the pipeline and a node made before
  (it has no flow row): nothing changes for them.
- **Changing the Type** swaps the rows; a token the two types share keeps its value.
- **A path on an input of one image gets a Frame row**: As typed, First, Middle, Last or a number, sent after the
  path. As typed is the default, so a node made before sends what it did.
- **Create node from the panel fills the node's rows** from the panel's placeholder: A placeholder, Current
  context when the reference names the session's entity, else Custom with its show and entity, the Type, the name
  split back into its tokens (or the Publish field when the template doesn't fit it), Version, Frame, Frames and
  Only files named. The node never keeps the reference as a path.

## Consequences

- The node asks the pipeline, not the farm, for its menus, as its other menus do: the node works in a Houdini that
  can't reach the farm's ShotGrid settings, and the panel works in a Nuke without `rdo_houdini`.
- The token rows are made and removed as the Type changes, so they are parm templates on the node, not on its HDA.
  Saving the hip file keeps them.
- Not tried in Houdini or against Rodeo's `rdo_flow` and ShotGrid: the tests run a stand-in of both.
