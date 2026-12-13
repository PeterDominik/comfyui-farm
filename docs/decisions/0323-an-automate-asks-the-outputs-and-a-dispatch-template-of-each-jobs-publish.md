# 0323. An Automate asks the outputs and a Dispatch template of each job's publish

Date: 2026-12-13. Status: accepted.

## Context

Decisions 0321 and 0322 put the farm's own publish graph into the dashboard's Submit form, the Queue and Batch
Submit: each output with its tick and its name, and Dispatch template after the publish. The Automate tab still
asked for a publish as it did before the graph: *Publish the result as a daily*, a step, a Nuke template and the
daily's description (decision 0084). In a show of the graph's that form was wrong twice. It offered a Nuke
template that isn't used there, and it had no way to leave an output out, to name one, or to have a template
follow the publish.

The board Peter agreed to on 13 December draws it as the batch's: "the same two ticks, set once for the whole
batch, or for a step of an Automate", with "the variants offered … the ones every shot of the batch can reach, so
project and facility templates; a shot that has its own template of that name uses its own".

An Automate differs from a job and from a batch in three ways.

- **Nobody sends it.** The form writes a line of options into ShotGrid (`sg_options`); Daiquiri pastes that line
  into a shell on every status flip that matches; the farm's graph `comfyfarm_trigger` reads it on a Tractor blade
  and asks the farm for the job. Whatever the form asks of the publish has to travel in that line. Its publish
  part is `--publishParams`, one Python dict literal of flat values (decision 0084), and the graph refuses a key
  it doesn't know.
- **It has no entity.** It fires on any shot of the sequences picked, some of which don't exist yet. There is no
  one shot whose templates to list, and none to check a template against when the form is saved.
- **It can fire itself.** An Automate that publishes a daily in a step it triggers on runs on its own result, so
  such a step is refused (decision 0084). A publish by the graph makes no Version; a Nuke template dispatched
  after it does, in the template's step, unless it is told not to.

## Decision

**In a show the graph publishes to, *Publish the result* has the graph's fields.** They are `publish.js`'s own,
wired a fourth time (`au_`): the outputs on one line with *Choose…*, and Dispatch template, off until ticked.
Both appear once Publish is ticked. The Nuke template's menu is hidden there, the tick reads *Publish the result*
and the description is the publish's. In any other show the form is as it was.

**The templates are asked for a shot it fires on**, the first picked, the one a Current placeholder's menus
already list (decision 0300). Only templates published on the project or the facility are offered, which every
shot it fires on can reach; a shot that has a template of that name of its own gets its own, since the nearest of
a name wins (decision 0318). Where none is on the project or the facility, the step and variant are typed.

**The two asks travel in `--publishParams`, as two dicts.** `outputs` is what the forms already send, an output
left out or its own name tokens. `dispatch_template` is the template's graph, step and variant, then only what
was set: an Automate's options are read by people in ShotGrid, and a Python literal holds no `None`. The farm's
one writer of options (`graph_options`) takes a dict as a value of those two keys only, three deep at most, and
writes it into the same single-quoted literal, so the line still reads back through a shell as the words it was
written as.

**Every text in them obeys the rule a prompt obeys**: none of `` " ' $ ` \ ; | & < > { } ``, one line, plain
ASCII. A refusal names the value by where it is: *Dispatch template's option hdri has ;*, *The frames output's
name has '*. So a template's description, or the value of one of its options, can't hold an apostrophe in an
Automate, where it can on Submit.

**The manager checks both before it writes them**, as it checks a job's at submit: the output exists and its name
can be made, Dispatch template is switched on, the template's words are ones a dispatch takes
(`Publisher.asked_of_graph`). It refuses an Automate that leaves every output out, since each job it queued would
then fail to publish. What only an entity can say, whether the shot has the template and which options that
template published, waits for each job: it is asked of the pipeline when the job is done and about to be
published, and a job whose shot doesn't have the template is not published, with why on its publish.

**Where a Nuke template publishes, the two are refused**, by the builder and by the farm's submit check after
it. The form has no field for them there and drops what a copied Automate held.

**Daiquiri's graph passes them on as they are.** `comfyfarm_trigger` accepts the two keys, requires each to be a
dict, and puts them in the `publish` object of the job it asks for. It checks nothing of them: the farm does,
when the job is asked. The graph's json doesn't change, only its script.

**The loop rule follows what makes a Version.** A publish by the graph may go to a trigger step: it sends no
daily. A Nuke template of a trigger step is refused unless *No daily* is ticked, because the daily that template
sends could flip to a trigger status. A Houdini template of a trigger step is warned about, not refused: whether
its render becomes a daily is the template's own doing, which the farm can't read.

**The builder says which road it took** (`publish_road`), and the page draws from that: beside the form, the
chain ends in "each output a publish of its own … No daily" and, when one is asked, "then the Nuke template
comp/Main is dispatched on the Version's shot".

**Try it on a Version** is unchanged in kind: the farm plans the job and checks its publish on that Version's
shot, now with the outputs and the template in the request, and says the template it would dispatch.

## Consequences

- An Automate in a show of the graph's publishes what the artist ticked under the names given, and one template
  follows every job it queues, with no one at the form when it fires.
- `graphs/comfyfarm_trigger` has to be copied to the bank folder before an Automate asks for either: a copy from
  before this decision refuses them (*publishParams has outputs*), and the job is not queued. An Automate that
  asks for neither runs on the old copy as before.
- The options grow: a template with many options set makes a long line in ShotGrid. Only what differs from the
  defaults is written, as for params.
- A shot that doesn't have the template is found out one job at a time, when that job is published, not when the
  Automate is saved. *Try it on a Version* finds it for one shot.
- A frame range of *start* or *step-N* needs the pipeline's lookup switched on
  (`publish.graph.dispatch_template.find.enabled`), as on every form: the manager writes it as numbers from each
  shot's own range when the job is published.
- Houdini's dispatch node writes its options with the same function but its graph, `comfyfarm_houdini`, doesn't
  take the two keys yet: that is the Houdini node's own pull request, with the Nuke panel's.
- Not tried on Rodeo's network: an Automate fired by Daiquiri with either key, and the form against the real
  lookup.
