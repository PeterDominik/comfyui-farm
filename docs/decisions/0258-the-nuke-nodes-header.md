# 0258. The Nuke node's header: picture on the left, text on the right, no icon in the DAG

Date: 2026-12-07. Status: accepted.

## Context

Decision 0228 put the workflow's picture on the AI Farm node in Nuke in two places: 240 pixels wide at
the top of its AI Farm tab, with the workflow's name and description under it, and as the node's
icon in the node graph. Peter tested it and said it doesn't look professional: the icon sits over the
node's label in the DAG, and the tab doesn't match the panels and the dashboard, which since 0253 show
a workflow as its picture on the left with its name and description on the right. He asked for that
layout in the node, written as HTML, or else no picture at all.

## Decision

- The tab's first knob (`cf_picture`, a Text_Knob, which Nuke draws as Qt rich text) is one header:
  a table with the picture (150 pixels wide) in the left cell and the workflow's name in bold above
  its description in the right cell. A workflow without a picture shows only its name and description.
- A Text_Knob doesn't wrap its text, so the header breaks the description into lines of 90 characters.
- The node graph shows no picture. A node made before this loses the icon 0228 gave it when its
  picture is applied again (Refresh, Rebuild). An icon that doesn't come from the farm's
  pictures folder is the artist's own, and it stays.
- The `Workflow` knob (`cf_workflow`) stays, because it is what marks a Group as an AI Farm node. It is
  hidden, since the header names the workflow, and the separate description knob is gone.
- A node made before keeps its old layout until Rebuild. A hidden `cf_header` knob marks the new one.

## Consequences

- The PNG kept in `~/.nuke/comfyfarm_pictures/` stays 240 pixels wide, so the header's 150 is drawn
  from a larger picture. The icon PNG is still written, but nothing shows it.
