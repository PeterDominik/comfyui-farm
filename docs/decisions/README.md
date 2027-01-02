# Decision records

One short file per design decision: what was decided, why, and what follows from it.
A record is not edited once merged, except for its status. A changed decision gets a new
record that names the one it replaces. `tests/test_docs.py` checks this index.

Records 0001-0093 were numbered in turn. A newer record takes the number of the pull request
that adds it, so there are gaps: open the pull request first, then name the record.

| No. | Decision | Status |
|---|---|---|
| [0001](0001-build-on-this-repo.md) | Build the AI layer on this repo; Tractor is a place to run jobs | accepted |
| [0002](0002-backend-blind-manager-and-runner-contract.md) | The manager is blind to the backend; runners sit behind a file contract | accepted |
| [0003](0003-definitions-from-reviewed-repo.md) | Process definitions come only from the reviewed repo and are pinned by hash | accepted |
| [0004](0004-job-classes-no-llm-serving.md) | Two job classes, and no LLM serving | accepted |
| [0005](0005-dispatch-targets.md) | Two dispatch targets, chosen per process | accepted |
| [0006](0006-retention.md) | Outputs are kept three days; a metrics row per job is kept | accepted |
| [0007](0007-policy-file-and-pilot-identity.md) | Policy is a file in the bank folder; identity is trusted for the pilot | accepted |
| [0008](0008-remote-runner-environments.md) | Runner environments are installed remotely from reviewed releases, never from scripts sent over the API | accepted |
| [0009](0009-workstation-windows.md) | Workstations join in timed windows | accepted |
| [0010](0010-observability.md) | Observability is a job timeline, GPU history, metrics and evals | accepted |
| [0011](0011-ci.md) | Tests run in CI on every pull request | accepted |
| [0012](0012-resident-runner-interface.md) | The agent talks to a resident runner through one in-process interface | accepted |
| [0013](0013-graph-built-where-the-job-runs.md) | The machine that runs a job builds its graph, from a stored request | accepted |
| [0014](0014-agents-report-what-they-can-run.md) | Agents report what they can run | accepted |
| [0015](0015-process-yaml.md) | A definition is a process.yaml: a shared head and a runner block | accepted |
| [0016](0016-manager-stores-requests-only.md) | The manager stores requests only, and keeps what a run submitted as the agent reports it | accepted |
| [0017](0017-environment-compared-on-the-agent.md) | Each agent compares its own environment and reports what differs | accepted |
| [0018](0018-jobs-name-no-node.md) | Jobs name no node: the manager plans by what a definition takes and writes | accepted |
| [0019](0019-the-head-says-what-a-definition-writes.md) | The head says what a definition takes and writes; the runner block, which node does it | accepted |
| [0020](0020-the-manager-checks-the-head.md) | The manager checks a definition's head; agents check how it wires its runner | accepted |
| [0021](0021-definitions-and-their-comfyui-half.md) | A definition's head is definitions.py; its ComfyUI half is runners/comfyui_workflow.py | accepted |
| [0022](0022-agents-probe-their-gpus.md) | Agents read their GPUs with nvidia-smi | accepted |
| [0023](0023-runners-free-their-vram.md) | A resident runner frees its VRAM on request, and only when idle | accepted |
| [0024](0024-environments-are-uv-projects.md) | Runner environments are uv projects in the repo, built on each machine with uv | accepted |
| [0025](0025-process-runner.md) | The process runner: a reviewed command in a runner environment, kept by a supervisor | accepted |
| [0026](0026-the-gpu-claim.md) | One runner's runs at a time on the card; the last one frees it first | accepted |
| [0027](0027-the-test-process.md) | The test process: a torch job that checks the process runner and the GPU claim | accepted |
| [0028](0028-environment-releases.md) | Environment releases: the repo's environment, published to the bank, checked by hash | accepted |
| [0029](0029-agents-report-environments.md) | Agents report the environments they have built, with their status | accepted |
| [0030](0030-wanted-environments.md) | What each machine should have: kept by the manager, done by the agent's environment manager | accepted |
| [0031](0031-rollouts.md) | Rollouts: one machine at a time, the canary first, gated by the check | accepted |
| [0032](0032-environments-on-the-machines-tab.md) | Environments and rollouts on the Machines tab: shown, not changed | accepted |
| [0033](0033-comfyui-sync-started-by-the-manager.md) | ComfyUI sync started by the manager, one machine at a time | accepted |
| [0034](0034-typed-artifacts.md) | Typed artifacts: one handler per kind of output | accepted |
| [0035](0035-the-core-leaves-outputs-to-their-handlers.md) | The core leaves each kind of output to its handler; texture sets stay the core's | accepted |
| [0036](0036-the-generic-route-for-a-new-kind.md) | The generic route for a new kind of output; files first | accepted |
| [0037](0037-movie-and-model.md) | Movie and model, each one file: phase 5's gate | accepted |
| [0038](0038-provenance-file.md) | A provenance file beside each job's outputs | accepted |
| [0039](0039-exr-stamp.md) | Each EXR map carries its job and its provenance file in its header | accepted |
| [0040](0040-job-metrics.md) | One metrics row per finished job, written where every change to a job passes | accepted |
| [0041](0041-sweeper-dry-run.md) | The sweeper lists only what provenance files name, and starts as a dry run | accepted |
| [0042](0042-sweeper-leaves-picked-folders.md) | The sweeper leaves folders the artist picked | accepted |
| [0043](0043-show-rules.md) | Show rules in policy.yaml, checked at plan; the last valid file stays in force | accepted |
| [0044](0044-licence-rules.md) | Licence rules against the models each definition lists | accepted |
| [0045](0045-quotas.md) | Quotas on what is queued or running at once, checked at plan | accepted |
| [0046](0046-policy-at-hand-out.md) | Show and licence rules checked again when a machine would take a queued job | accepted |
| [0047](0047-policy-tab.md) | A read-only Policy tab on the dashboard | accepted |
| [0048](0048-prometheus-metrics.md) | Prometheus metrics from what the manager holds, every family a gauge | accepted |
| [0049](0049-gpu-history.md) | GPU history kept by the manager, sampled from what agents report | accepted |
| [0050](0050-dashboard-usage-and-gpu-graphs.md) | GPU history graphs and a Usage tab on the dashboard, drawn by hand from the manager's own numbers | accepted |
| [0051](0051-nuke-farm-node.md) | A workflow as a node in the Nuke script | accepted |
| [0052](0052-alerts.md) | Alerts checked by the manager, raised once and cleared by themselves, optionally posted to Google Chat | accepted |
| [0053](0053-evals.md) | Evals are farm jobs pinned to a machine, checked by its agent, gating rollouts and syncs | accepted |
| [0054](0054-provider-registry-and-catalogue.md) | Menus by provider, then task: a provider registry and a task list in the repo, outside the fingerprint | accepted |
| [0055](0055-gateway-target-and-lanes.md) | API definitions go to a gateway agent's lanes; outside providers are off until switched on | accepted |
| [0056](0056-gateway-agent-and-api-runner.md) | The gateway is an agent with the API runner alone; keys stay on it, and a job is never sent twice | accepted |
| [0057](0057-running-the-gateway.md) | Running the gateway: farmctl roles, a stand-in started from gateway.yaml, key files as editors save them | accepted |
| [0058](0058-outside-providers-in-the-policy.md) | Outside providers in the policy: none for a show until a rule allows it | accepted |
| [0059](0059-prices-and-estimates.md) | Prices and estimates: a reviewed cost block per API definition, priced with the provider's price that day | accepted |
| [0060](0060-ledger-and-caps.md) | The ledger and caps: each paid job held against its show's cap as it is queued, and never guessed down | accepted |
| [0061](0061-the-providers-bills.md) | The providers' bills: read by the gateway when the manager asks, and settling the ledger | accepted |
| [0062](0062-fal-ai-live.md) | fal.ai live: a gateway.yaml setting, with fal.ai keeping as little as it can | accepted |
| [0063](0063-batch-class-preemption-and-resume.md) | Batch jobs: after artists' jobs, preempted with a file, resumed from a folder beside their outputs | accepted |
| [0064](0064-an-artists-job-preempts-a-batch-job.md) | An artist's job with no free GPU stops one batch job, the fastest for it, and waits for that GPU | accepted |
| [0065](0065-fal-definitions-drafted-from-fal.md) | fal.ai definitions drafted from fal.ai's own description, through the gateway, and reviewed by hand | accepted |
| [0066](0066-workflows-turned-off-in-the-managers-config.md) | Workflows turned off in the manager's config: kept in the repo, in no menu or list | accepted |
| [0067](0067-no-shows-in-menu-yaml-takes-the-menu-off-shotgrid.md) | No shows in menu.yaml takes the farm's menu off ShotGrid | accepted |
| [0068](0068-jobs-with-no-input-image.md) | Jobs with no input image: the Output folder says the show and names the result | accepted |
| [0069](0069-what-a-choice-sends.md) | What a choice sends: runner.values, and FLUX 2 Pro by the megapixel | accepted |
| [0070](0070-licences-cleared-for-production.md) | Licences cleared for production: every model listed, the rest on rnd only | accepted |
| [0071](0071-a-price-by-the-token.md) | A price by the token: the reviewed one, never fal.ai's "$1 a unit" | accepted |
| [0072](0072-work-resolution-for-plates.md) | work_resolution scales movies too; the masking workflows work at 1920 | accepted |
| [0073](0073-videos-from-an-api-provider.md) | Videos from an API provider: the job's movie | accepted |
| [0074](0074-a-video-as-its-frames.md) | A video model's result as its frames, for Nuke | accepted |
| [0075](0075-the-node-packs-requirements-are-pinned.md) | The node packs' requirements are pinned in the environment file | accepted |
| [0076](0076-raw-values-as-float-exrs.md) | Raw values as float EXRs, written by ComfyFarm Save Image; a Utility menu | accepted |
| [0077](0077-video-inputs.md) | Video inputs: a clip sent to an outside provider as one MP4 | accepted |
| [0078](0078-a-shots-camera-from-depth-anything-3.md) | A shot's camera from Depth Anything 3, as a Nuke script: a spike on rnd | accepted |
| [0079](0079-workflow-pictures-and-search.md) | The dashboard's workflow pickers: one for Submit and Batch, a search, pictures | accepted |
| [0080](0080-rodeo-fx-look-for-the-dashboard.md) | The dashboard in Rodeo FX's look: light by default, a dark theme, Sharp Grotesk | accepted |
| [0081](0081-the-dashboard-as-the-mockup-draws-it.md) | The dashboard as the approved mockup draws it; Sharp Grotesk by Rodeo's own file names | accepted |
| [0082](0082-dashboard-feedback-round-two.md) | The dashboard after the second round of feedback | accepted |
| [0083](0083-admin-holds-the-farms-pages.md) | The artist's tabs, then Admin with the farm's own pages behind one switch | accepted |
| [0084](0084-automates-built-on-the-dashboard.md) | Daiquiri Automates built and tried on the dashboard, their options written by the farm | accepted |
| [0085](0085-automates-published-to-shotgrid.md) | The farm's Automates written to ShotGrid by the pipeline's client, and listed across shows | accepted |
| [0086](0086-griptape-cloud-gateway-provider.md) | Griptape Cloud as a gateway provider: its model proxy spoken directly, no engine on the farm | accepted |
| [0087](0087-a-clip-as-good-as-the-provider-takes.md) | A clip as good as the provider takes: the gateway steps the encode up until it fits | accepted |
| [0088](0088-ltx-alpha-generation-from-griptape-cloud.md) | LTX alpha generation from Griptape Cloud: the first Griptape definition, on rnd first | accepted |
| [0089](0089-the-griptape-definition-is-published-through-daiquiri.md) | The Griptape definition is published through Daiquiri, like the ComfyUI ones | accepted |
| [0090](0090-automates-may-run-outside-providers-workflows.md) | Automates may run an outside provider's workflow, with the farm's money guards standing | accepted |
| [0091](0091-the-panel-in-houdini.md) | The panel in Houdini, through a host adapter | accepted |
| [0092](0092-the-comfyfarm-dispatch-node-in-houdini.md) | Houdini's ComfyFarm node is a dispatch_graph_rdo running the farm's graph | accepted |
| [0093](0093-the-dashboard-loads-less-and-draws-less.md) | The dashboard loads less and draws less | accepted |
| [0198](0198-a-graph-of-its-own-for-houdini.md) | A graph of its own for Houdini: comfyfarm_houdini, beside Daiquiri's comfyfarm_trigger | accepted |
| [0199](0199-the-header-in-three-parts-and-pages-full-width.md) | The header in three parts, and pages the window's full width | accepted |
| [0201](0201-the-queue-shows-each-jobs-provider.md) | The Queue shows each job's provider | accepted |
| [0202](0202-automates-on-picked-shots-in-four-clear-steps.md) | Automates on picked shots, in four clear steps | accepted |
| [0203](0203-batch-variations-a-row-for-each-combination.md) | Batch's Variations: one input, a row for each combination | accepted |
| [0204](0204-workflows-ported-from-comfyui-templates.md) | Workflows ported from ComfyUI's templates: hidden until run on a GPU, each model under its own licence | accepted |
| [0207](0207-a-decision-record-takes-its-pull-requests-number.md) | A decision record takes its pull request's number | accepted |
| [0208](0208-houdinis-node-runs-one-image-workflows.md) | Houdini's ComfyFarm node runs workflows that take one image | accepted |
| [0209](0209-houdinis-node-takes-the-output-folder.md) | Houdini's ComfyFarm node takes the panel's output folder | accepted |
| [0210](0210-comfyfarm-in-a-rops-right-click-menu.md) | ComfyFarm in a ROP's right-click menu | accepted |
| [0211](0211-forms-centred-tables-full-width.md) | The forms centred, the tables full width; the queue's Provider before its Workflow | accepted |
| [0212](0212-select-all-and-invert-among-picked-shots.md) | Select all and Invert among a sequence's picked shots | accepted |
| [0213](0213-submits-workflow-cards-a-page-at-a-time.md) | Submit's workflow cards a page at a time, the artists' first | accepted |
| [0214](0214-the-comfyfarm-node-says-why-it-has-no-input.md) | The ComfyFarm node says why it has no input | accepted |
| [0215](0215-batch-variations-a-table-whose-every-row-is-one-job.md) | Batch's Variations: a table whose every row is one job, and When each job is done | accepted |
| [0216](0216-griptape-models-by-their-artifacts.md) | More Griptape Cloud models, and every file read from the generation's artifacts | accepted |
| [0217](0217-the-griptape-image-workflows.md) | The Griptape image workflows, as the farm's definitions | accepted |
| [0219](0219-the-griptape-video-workflows.md) | The Griptape video workflows, as the farm's definitions | accepted |
| [0220](0220-frames-from-a-zip-and-ltx-hdr.md) | Frames from a model's ZIP, and LTX HDR from Griptape Cloud | accepted |
| [0221](0221-a-file-from-an-api-definition-and-rodin.md) | A file from an API definition, and Rodin from Griptape Cloud | accepted |
| [0222](0222-seedvr2-upscaling-at-fal.md) | SeedVR2 upscaling, at fal.ai | accepted |
| [0224](0224-placeholder-reads-for-a-slapcomp.md) | Placeholder Reads for a slapcomp, from the Nuke panel | accepted |
| [0226](0226-the-panel-finds-workflows-as-the-dashboard-does.md) | The panel finds workflows as the dashboard does | accepted |
| [0228](0228-the-workflows-picture-on-its-node.md) | The workflow's picture on its node; the panel's cards keep their size | accepted |
| [0230](0230-the-graph-looks-up-a-publish.md) | The Houdini graph looks up an input that names a publish | accepted |
| [0231](0231-the-comfyfarm-node-is-a-form.md) | Houdini's ComfyFarm node is a form, and its graph fields are hidden | accepted |
| [0232](0232-comfyfarm-in-the-rop-networks-right-click-menu.md) | ComfyFarm in the ROP network's right-click menu, as Nuke's node graph has it | accepted |
| [0233](0233-the-nodes-input-as-a-publish-placeholder.md) | The ComfyFarm node's input as a publish placeholder | accepted |
| [0234](0234-from-the-job-above.md) | From the job above: the version this submit makes | accepted |
| [0235](0235-a-job-keeps-its-published-inputs.md) | A job keeps which published files its inputs were read from | accepted |
| [0236](0236-plan-only-on-the-comfyfarm-node.md) | Plan only on the ComfyFarm node | accepted |
| [0237](0237-the-nodes-input-is-a-placeholder-or-a-path.md) | The node's Input is a placeholder or a path, and nothing is read off the nodes above | accepted |
| [0238](0238-an-exrs-colour-can-be-in-a-layer.md) | An EXR's colour can be in a layer | accepted |
| [0239](0239-a-publish-can-go-to-an-asset.md) | A publish can go to an asset | accepted |
| [0240](0240-a-publish-that-sends-nothing-to-tractor-has-failed.md) | A publish that sends nothing to Tractor has failed | accepted |
| [0241](0241-an-asset-is-dispatched-with-batch-assets.md) | An asset is dispatched with --batch-assets | accepted |
| [0242](0242-the-form-says-shot-asset-or-sequence.md) | The form says whether a publish goes to a shot, an asset or a sequence | accepted |
| [0243](0243-the-dashboards-publish-to-field.md) | The dashboard's Publish to field | accepted |
| [0244](0244-artists-see-ai-farm-the-code-keeps-comfyfarm.md) | Artists see AI Farm; the code keeps comfyfarm | accepted |
| [0245](0245-publish-to-in-nuke.md) | Publish to in Nuke: the panel and the ComfyFarm node | accepted |
| [0246](0246-publish-to-in-houdini.md) | Publish to in Houdini: the node's Context, or an asset, sequence or shot | accepted |
| [0251](0251-publish-to-picked-in-the-nuke-node.md) | The Nuke node's Publish to name is picked from a list | accepted |
| [0252](0252-sync-looks-past-file-modes.md) | ComfyUI sync looks past file modes | accepted |
| [0253](0253-one-submission-layout-batch-in-three-steps.md) | One submission layout in the dashboard and the panels; Batch in three steps | accepted |
| [0255](0255-the-nodes-submit-checks-where-it-publishes.md) | The Houdini node's submit checks where Publish when done goes | accepted |
| [0256](0256-batchs-state-column-is-not-pinned.md) | Batch's State column is not pinned | accepted |
| [0258](0258-the-nuke-nodes-header.md) | The Nuke node's header: picture on the left, text on the right, no icon in the DAG | accepted |
| [0259](0259-template-ports-shown-and-image-split-in-three.md) | The template ports are shown to artists, and Image is split into create, edit and upscale | accepted |
| [0260](0260-the-houdini-nodes-header.md) | The Houdini node's header: the workflow's name and description, no picture | accepted |
| [0263](0263-files-that-are-not-images.md) | Files that are not images: passed through with a type, converted on the farm, published through Houdini | accepted |
| [0264](0264-an-input-can-be-a-file-that-is-not-an-image.md) | An input can be a file that is not an image, read by the run as it is | accepted |
| [0265](0265-geometry-is-one-kind-of-output-with-named-outputs.md) | Geometry is one kind of output with named outputs, each with a role | accepted |
| [0267](0267-nuke-and-houdini-list-only-what-production-may-run.md) | Nuke and Houdini list only the workflows production may run by licence | accepted |
| [0269](0269-the-farm-writes-geometry-from-a-runs-arrays.md) | The farm writes geometry from a run's arrays, in the `geo` environment | accepted |
| [0270](0270-on-rnd-the-menus-list-what-rnd-may-run.md) | On rnd the menus list the workflows its licence rules allow | accepted |
| [0271](0271-depth-anything-3s-shot-as-geometry-in-metres.md) | Depth Anything 3's shot as geometry in metres, from a ComfyUI graph | accepted |
| [0273](0273-the-farm-reads-geometry-into-arrays-for-a-process.md) | The farm reads geometry into arrays for a process, in the `geo` environment | accepted |
| [0274](0274-import-outputs-makes-the-node-each-file-needs.md) | Import outputs makes the node each of a job's files needs, in Nuke and Houdini | accepted |
| [0275](0275-houdinis-client-exports-a-node-as-the-usd-a-job-reads.md) | Houdini's client exports a node as the USD a job reads | accepted |
| [0276](0276-nedo-as-a-process-in-a-linux-only-environment.md) | NeDO as a process on rnd, in a runner environment for Linux only | accepted |
| [0277](0277-the-houdini-node-is-made-for-every-workflow.md) | Houdini's AI Farm node is made for every workflow, and checks its required fields at submit | accepted |
| [0279](0279-a-studio-may-read-every-usd-in-its-own-unit.md) | A studio may read every USD in its own unit | accepted |
| [0282](0282-a-process-result-goes-back-to-the-prims-its-points-came-from.md) | A process's result goes back to the prims its points came from | accepted |
| [0283](0283-a-process-finds-its-weights-in-the-farms-weights-folder.md) | A process finds its weights in the farm's weights folder | accepted |
| [0284](0284-nedo-pins-a-point-to-the-body-with-vellums-pintoanimation.md) | NeDO pins a point to the body with Vellum's pintoanimation | accepted |
| [0288](0288-a-run-frees-the-card-before-its-outputs-are-collected.md) | A run frees the card before its outputs are collected | accepted |
| [0289](0289-the-houdini-graph-makes-a-publishs-alembic-one-usd.md) | The Houdini graph makes a publish's Alembic one USD | accepted |
| [0290](0290-every-input-on-the-houdini-node-is-a-placeholder-or-a-path.md) | Every input on the Houdini node is a placeholder or a path | accepted |
| [0291](0291-a-cache-placeholder-says-its-frames.md) | A cache placeholder says its frames | accepted |
| [0292](0292-one-resolver-copied-into-each-graph.md) | One resolver, copied into each graph | accepted |
| [0293](0293-a-placeholders-menus-from-the-pipelines-published-files.md) | A placeholder's menus come from the pipeline's published files | accepted |
| [0294](0294-depth-anything-3-on-several-plates-at-once.md) | Depth Anything 3 on several plates at once | accepted |
| [0295](0295-the-manager-looks-a-placeholder-up-at-submit.md) | The manager looks a placeholder up at submit | accepted |
| [0296](0296-a-paths-frame-named-by-where-it-is.md) | A path's frame named by where it is | accepted |
| [0297](0297-every-input-on-the-panel-is-a-path-or-a-placeholder.md) | Every input on the panel is a path or a placeholder | accepted |
| [0298](0298-the-nodes-placeholder-name-one-row-per-token.md) | The node's placeholder name is one row per token | accepted |
| [0299](0299-every-input-on-the-dashboard-is-a-path-or-a-placeholder.md) | Every input on the dashboard is a path or a placeholder | accepted |
| [0300](0300-an-automates-inputs-the-version-that-fired-a-placeholder-or-a-path.md) | An Automate's inputs: the Version that fired, a placeholder or a path | accepted |
| [0301](0301-an-exr-inputs-converted-frames-are-kept-beside-it.md) | An EXR input's converted frames are kept beside it | accepted |
| [0302](0302-the-panel-and-the-nuke-node-in-sections-as-a-houdini-node.md) | The panel and the Nuke node in sections, as a Houdini node | accepted |
| [0304](0304-a-long-exr-input-is-converted-on-tractor-before-a-gpu-takes-the-job.md) | A long EXR input is converted on Tractor before a GPU takes the job | accepted |
| [0305](0305-the-prep-graph-runs-the-farms-own-conversion-in-eight-lanes.md) | The prep graph runs the farm's own conversion, in eight lanes | accepted |
| [0306](0306-the-prep-graph-races-the-gpu-instead-of-holding-the-job.md) | The prep graph races the GPU instead of holding the job | accepted |
| [0307](0307-an-alembic-input-from-a-form-is-made-one-usd-by-the-prep-graph.md) | An Alembic input from a form is made one USD by the prep graph | accepted |
| [0309](0309-an-alembic-typed-as-a-path-is-made-one-usd-by-the-prep-graph.md) | An Alembic typed as a path is made one USD by the prep graph | accepted |
| [0310](0310-the-farm-publishes-every-output-itself-through-one-graph.md) | The farm publishes every output itself, through one graph | accepted |
| [0311](0311-a-publish-by-the-farms-graph-is-asked-for-by-id-claimed-once-and-answered.md) | A publish by the farm's graph is asked for by id, claimed once, and answered | accepted |
| [0312](0312-a-jobs-geometry-is-published-by-the-graph-one-usd-a-publish.md) | A job's geometry is published by the graph, one USD a publish | accepted |
| [0313](0313-a-publish-depends-on-the-publishes-the-job-was-made-from.md) | A publish depends on the publishes the job was made from | accepted |
| [0314](0314-the-raw-daily-is-create-daily-on-the-published-frames-when-asked.md) | The raw daily is create_daily on the published frames, when asked | accepted |
| [0315](0315-a-presentation-is-a-nuke-template-on-the-published-frames-when-asked.md) | A presentation is a Nuke template on the published frames, when asked | replaced by 0320 |
| [0316](0316-opening-a-published-workfile-builds-the-jobs-ai-farm-node.md) | Opening a published workfile builds the job's AI Farm node | accepted |
| [0317](0317-dispatch-template-a-published-template-dispatched-after-a-publish-as-batchquiri-does.md) | Dispatch template: a published template dispatched after a publish, as Batchquiri does | accepted |
| [0318](0318-the-farm-asks-the-pipeline-which-templates-an-entity-has.md) | The farm asks the pipeline which templates an entity has | accepted |
| [0319](0319-a-jobs-pictures-are-published-as-render-with-step-ai.md) | A job's pictures are published as render with step ai | accepted |
| [0320](0320-the-farms-own-presentation-is-removed-only-published-templates-follow-a-publish.md) | The farm's own presentation is removed: only published templates follow a publish | accepted |
| [0321](0321-the-dashboards-forms-list-each-output-of-a-publish-and-offer-dispatch-template.md) | The dashboard's forms list each output of a publish and offer Dispatch template | accepted |
| [0322](0322-a-batch-asks-the-same-outputs-and-one-dispatch-template-of-every-job.md) | A batch asks the same outputs and one Dispatch template of every job | accepted |
| [0323](0323-an-automate-asks-the-outputs-and-a-dispatch-template-of-each-jobs-publish.md) | An Automate asks the outputs and a Dispatch template of each job's publish | accepted |
| [0326](0326-the-panels-publish-fields-are-the-dashboards-the-outputs-and-dispatch-template.md) | The panel's publish fields are the dashboard's: the outputs and Dispatch template | accepted |
| [0327](0327-the-ai-farm-nodes-two-ticks-are-knobs-and-the-panels-fields-hold-the-rest.md) | The AI Farm node's two ticks are knobs, and the panel's fields hold the rest | accepted |
| [0328](0328-houdinis-node-asks-the-outputs-and-a-dispatch-template-in-the-rows-the-farm-writes.md) | Houdini's node asks the outputs and a Dispatch template in the rows the farm writes | accepted |
| [0330](0330-the-raw-daily-is-a-tick-with-the-outputs-where-the-farm-offers-one.md) | The raw daily is a tick with the outputs, where the farm offers one | accepted |
| [0331](0331-each-picture-carries-the-jobs-record-and-nuke-builds-the-node-from-a-read.md) | Each picture carries the job's record, and Nuke builds the node from a Read | accepted |
| [0332](0332-an-automates-placeholder-is-typed-or-picked.md) | An Automate's placeholder is typed or picked | accepted |
| [0333](0333-dispatch-template-asks-the-pipeline-one-step-at-a-time-and-the-panels-publish-fields-are-chunks.md) | Dispatch template asks the pipeline one step at a time, and the panel's publish fields are chunks | accepted |
| [0334](0334-sync-gives-comfy-envs-environments-comfyuis-aimdo-and-kitchen.md) | Sync gives comfy-env's environments ComfyUI's comfy-aimdo and comfy-kitchen | accepted |
| [0335](0335-an-outputs-name-tokens-are-editable-menus-and-dispatch-template-is-a-section-of-its-own.md) | An output's name tokens are editable menus, and Dispatch template is a section of its own | accepted |
| [0337](0337-dvd-video-depth-as-a-process-not-the-comfy-dvd-node-pack.md) | DVD video depth as a process on rnd, not through the comfy-dvd node pack | accepted |
| [0338](0338-a-person-restarts-comfyui-from-the-machines-tab-when-idle.md) | A person restarts ComfyUI from the Machines tab, when the farm has nothing on it | accepted |
| [0339](0339-comfy-tatami-as-a-texture-port-without-seamless-tiling.md) | Comfy Tatami as a texture workflow ported from its template, without seamless tiling | accepted |
| [0340](0340-houdini-makes-a-materialx-material-from-a-texture-jobs-maps.md) | Houdini makes a MaterialX material from a texture job's maps | accepted |
| [0342](0342-tatami-seamless-tiling-is-a-param-off-by-default.md) | Comfy Tatami's seamless tiling is a param, off by default | accepted |
| [0343](0343-a-texture-jobs-height-map-drives-the-materials-displacement.md) | A texture job's height map drives the material's displacement | accepted |
| [0344](0344-a-triplanar-material-from-a-texture-jobs-maps.md) | A triplanar material from a texture job's maps | accepted |

| [0345](0345-a-texture-workflow-with-no-input-is-one-1001-tile.md) | A texture workflow with no input is one 1001 tile | accepted |
| [0346](0346-tatami-from-a-prompt-with-qwen-image-for-production.md) | Tatami from a prompt with Qwen-Image 2512, for production | accepted |
| [0348](0348-arnold-materials-from-a-texture-jobs-maps.md) | Arnold materials from a texture job's maps | accepted |
| [0350](0350-mari-imports-a-texture-jobs-maps-as-channels-and-a-shader.md) | Mari imports a texture job's maps as channels and a shader | accepted |
| [0351](0351-mari-starts-from-a-folder-on-mari-script-path.md) | Mari starts AI Farm from a folder on MARI_SCRIPT_PATH | accepted |
| [0352](0352-mari-imports-through-a-template-and-stretches-maps-that-arent-square.md) | Mari imports through a $UDIM template and stretches maps that aren't square | accepted |
| [0353](0353-kimodo-text-to-motion-as-a-process-with-a-maya-scene.md) | Kimodo text to motion as a process, its motion written as BVH and a Maya scene | accepted |
| [0354](0354-maya-imports-a-jobs-files-and-makes-a-motion-a-humanik-character.md) | Maya imports a job's files and makes a motion a HumanIK character | accepted |
| [0355](0355-maya-starts-from-a-module-on-maya-module-path.md) | Maya starts AI Farm from a module on MAYA_MODULE_PATH | accepted |
| [0356](0356-maya-start-up-runs-without-file-and-raises-nothing.md) | Maya's start-up script runs without __file__ and raises nothing | accepted |
| [0357](0357-kimodo-resamples-with-its-own-slerp-and-euler-filters-the-scene.md) | Kimodo's takes are resampled with the farm's own slerp, and the Maya scene is Euler-filtered | accepted |
| [0359](0359-fewer-informative-lines-on-the-submission-forms.md) | Fewer informative lines on the submission forms: the rest on hover | accepted |
| [0360](0360-actionmesh-v2-animates-a-mesh-from-a-plate-as-a-process.md) | ActionMesh V2 animates a mesh from a plate, as a process on rnd | accepted |
| [0361](0361-gnm-v4-heads-from-a-plate-and-from-a-seed-as-processes.md) | GNM v4: a head fitted to a plate and one made from a seed, as processes | accepted |
| [0362](0362-h3-vanish-anything-the-plates-length-and-framing-kept.md) | H3 Vanish Anything: the plate's length and framing kept around the author's graph | accepted |
| [0363](0363-a-machine-that-fails-its-health-check-takes-no-new-job.md) | A machine that fails its own health check takes no new job until a check passes | accepted |
| [0364](0364-a-comfyui-run-has-a-time-limit-and-may-not-go-silent.md) | A ComfyUI run has a time limit and may not go silent; a ComfyUI that won't stop it takes no more | accepted |
| [0365](0365-a-failure-that-was-the-machines-runs-once-more-elsewhere.md) | A failure that was the machine's runs once more on another machine, and a ComfyUI at fault is restarted | accepted |
| [0367](0367-a-machine-stands-trial-before-it-takes-artists-jobs.md) | A machine stands trial, its evals passing on it, before it takes artists' jobs | accepted |
| [0370](0370-a-machines-thirty-days-are-recorded-and-a-drain-can-be-planned-for-a-time.md) | A machine's thirty days are recorded, and a drain can be planned for a time | accepted |
