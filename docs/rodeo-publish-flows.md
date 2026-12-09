# Publish flows available in the Rodeo FX pipeline

> Kept in this repo for reference (received from Rodeo's pipeline team on 2026-12-09). It is a snapshot of
> `rdo_publish_flow_configs` 11.7.0: regenerate it with the call below when the package changes.

> Handoff for an LLM. Generated 2026-12-09 by calling `rdo_flow.getAvailableFlowConfigs()`.
> Source of truth: rez package `rdo_publish_flow_configs` version `11.7.0` (`/rdo/software/rez/packages/rdo_publish_flow_configs/11.7.0/configs`). **130 flows.**

## What a flow is

A *flow* (publish flow) is the contract for one kind of publishable data in the Rodeo publish pipeline. Each flow is one YAML file in `configs/` and defines: the `publishType`, the naming `template` and its tokens, the flows it depends on, and which departments (terminals) can produce (`origins`) or consume (`destinations`) it.

## How to query (Python, inside the Rodeo rez environment)

The module is **`rdo_flow`** (singular, rez package `rdo_flow`, not `rdo_flows`). It is not importable from a plain shell; launch through the pipeline launcher, e.g.:

```bash
source /rdo/rodeo/setup/rdo_rez_launcher/current/env/set_context.sh <SHOW>
/rdo/rodeo/setup/rdo_rez_launcher/current/rdo_rez_launcher.bash -a shell -c python -c "import rdo_flow; print(rdo_flow.getAvailableFlowConfigs())"
```

```python
import rdo_flow

names = rdo_flow.getAvailableFlowConfigs()      # tuple[str], sorted, one per YAML in configs/
flow = rdo_flow.PublishFlow('camera')           # raises ValueError for an unknown name
flow.publishType, flow.template, flow.origins, flow.destinations
flow.mandatoryDependencies                      # flows that must be published first
flow.getTemplateTokens()                        # all tokens in the naming template
flow.getTemplateMandatoryTokens()               # tokens you must supply
flow.getPublishName(instanceName='main_001')    # KeyError if a mandatory token is missing
flow.documentation                              # full YAML documentation text
rdo_flow.getAllTemplateTokens()                 # every token used across all flows
```

Exports of `rdo_flow`: ``Flow`, `PublishFlow`, `CustomPublishFlow`, `getAvailableFlowConfigs`, `getAllTemplateTokens``.

## Rules for an LLM using this list

- Only flow names in the tables below are valid. Do not invent names; `PublishFlow(name)` raises `ValueError` otherwise.
- Flow names with a dot (e.g. `geometry.usd`, `camera.atom`) are distinct flows, not subfields of the base flow.
- Publish `mandatoryDependencies` first, and always supply every `mandatoryTokens` value.
- `origins` / `destinations` are department terminals; a flow can only be produced from and sent to those.
- This list reflects the rez version above; it changes with the package version. Re-run the call to refresh.

## Index (130 flows)

`HDA`, `animatedSkeleton`, `animation.atom`, `animation.picker`, `animation`, `arnoldSceneSource`, `assetAssembly`, `assetDescription`, `assetPackageAssembly`, `camera.atom`, `camera.usd`, `camera`, `cameraRig`, `colorCorrect`, `config.rdo`, `crowd.usd`, `customData`, `deformedGeometry.cache`, `deformedGeometry.houdini`, `deformedGeometry.usd`, `deformedGeometry`, `delivery`, `flameBatch`, `flameClip`, `gaussianSplattingTraining`, `geometry.cache`, `geometry.houdini`, `geometry.usd`, `geometry`, `golaemAsset`, `golaemLayout`, `golaemSimCache`, `golaemUsd`, `groom.cache`, `groom.houdini`, `groom.usd`, `groom`, `haroldHDA`, `instancer.cache`, `instancer.houdini`, `instancer.usd`, `instancer`, `layout.usd`, `lensDistortion`, `lightRig.usd`, `lightRig`, `lightTexture`, `lightTexture_iteration`, `lookdev.usd`, `lookdev`, `materialLibrary`, `materialTemplate`, `materials`, `mobuCharacterPreset`, `mocapRig`, `movie`, `nukeWriteProfile`, `objectAssignments`, `objectAttributes`, `ocioConfig`, `paintLayer`, `paintLayerExportSettings`, `paintLayerStack`, `particles.cache`, `particles.houdini`, `particles.usd`, `particles`, `plate`, `plateBundle`, `plate_iteration`, `precomp`, `precomp_iteration`, `referenceImage`, `referenceOffline`, `render.comp`, `render.comp_iteration`, `render.flame`, `render.paint`, `render.paint_iteration`, `render.roto`, `render.roto_iteration`, `render`, `render_iteration`, `rerack`, `retime`, `rig`, `rigModule`, `rigStructure`, `scheduledSync`, `shotAssembly`, `shotDescription`, `skinBinding.usd`, `slicedAudio`, `sopGraph`, `studiolib`, `techCheckConfigs`, `techCheckResults`, `textureBundle`, `textureBundle2`, `toolPackage`, `trackers2d`, `transform`, `turntableAssetsConfigs`, `turntableBundleSettings`, `usdLayer`, `usdLayerStack`, `usdLighting`, `usdManifest`, `usdManifestTemplate`, `usdOvr.animCache`, `usdOvr.attrs`, `usdOvr.groom`, `usdOvr.uvs`, `usdOvr`, `usdPayloadPackage`, `usdRenderSettings`, `usdSublayer`, `usdTransform`, `uvs.usd`, `uvs`, `vdbass`, `volume.cache`, `volume.houdini`, `volume.usd`, `volume`, `volume2`, `workfile`, `workfileChunk`, `workfileContextOptions`, `workfileTemplate`

## Summary table

| Flow | publishType | Template | Mandatory tokens | Mandatory dependencies | Origins | Destinations |
|---|---|---|---|---|---|---|
| `HDA` | `HDA` | `{instanceName}.{step}.{part}.{variant}` | `instanceName`, `step` | `workfile` | `environment`, `creatureFx`, `fx` | `environment`, `creatureFx`, `fx` |
| `animatedSkeleton` | `animatedSkeleton` | `{instanceName}.{variant}.{part}` | `instanceName` | - | `mocap`, `animation` | `mocap`, `animation`, `ARS` |
| `animation.atom` | `animation.atom` | `{step}.{instanceName}.{part}.{variant}` | `step`, `instanceName` | - | `bodyMatchMove`, `layout`, `animation` | `layout`, `animation` |
| `animation.picker` | `animation.picker` | `{project}.{asset}.{pickerType}` | `project`, `asset`, `pickerType` | - | `animation` | `animation` |
| `animation` | `animation` | `{step}.{instanceName}.{part}.{variant}` | `step`, `instanceName` | - | - | - |
| `arnoldSceneSource` | `arnoldSceneSource` | `{instanceName}.{step}.{applicationName}.{lod}.{variant}.{part}` | `instanceName`, `step`, `applicationName`, `lod` | - | `fx`, `lighting` | `fx`, `lighting` |
| `assetAssembly` | `assetAssembly` | `{name}.{step}.{variant}` | `name` | - | `setdressing` | `lighting` |
| `assetDescription` | `assetDescription` | `{name}.{variant}` | `name` | - | - | - |
| `assetPackageAssembly` | `assetPackageAssembly` | `{name}.{variant}` | `name`, `variant` | - | - | - |
| `camera.atom` | `camera.atom` | `{step}.{instanceName}` | `step`, `instanceName` | `workfile` | `layout`, `animation` | `layout`, `animation` |
| `camera.usd` | `camera.usd` | `{step}.{instanceName}.{part}.{variant}` | `step`, `instanceName` | - | `animation`, `cmm`, `layout` | `animation`, `bodyMatchMove`, `cfx`, `compositing`, `fx`, `layout`, `lighting` |
| `camera` | `camera` | `{instanceName}.{variant}` | `instanceName` | `workfile` | `animation`, `cmm`, `layout` | `animation`, `bodyMatchMove`, `cfx`, `compositing`, `fx`, `layout`, `lighting` |
| `cameraRig` | `cameraRig` | `{instanceName}.{variant}` | `instanceName` | - | `rig` | `cmm`, `layout`, `animation` |
| `colorCorrect` | `colorCorrect` | `{elementName}.{cdlType}` | `elementName`, `cdlType` | - | `ingest`, `comp` | `comp`, `cg`, `layout`, `mp` |
| `config.rdo` | `config.rdo` | `{step}.{configApplication}.{name}.{variant}.{part}` | `name` | - | - | - |
| `crowd.usd` | `crowd.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `crw` | `cfx`, `lighting` |
| `customData` | `customData` | `{name}.{variant}.{step}` | `name`, `step` | - | - | - |
| `deformedGeometry.cache` | `deformedGeometry.cache` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | - | - |
| `deformedGeometry.houdini` | `deformedGeometry.houdini` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `bodyMatchMove`, `layout`, `animation`, `creatureFx`, `fx` | `layout`, `animation`, `creatureFx`, `fx`, `lighting` |
| `deformedGeometry.usd` | `deformedGeometry.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `bodyMatchMove`, `layout`, `animation`, `creatureFx`, `fx` | `layout`, `animation`, `creatureFx`, `fx`, `lighting` |
| `deformedGeometry` | `deformedGeometry` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `bodyMatchMove`, `layout`, `animation`, `creatureFx`, `fx` | `layout`, `animation`, `creatureFx`, `fx`, `lighting` |
| `delivery` | `delivery` | `{variant}.{codec}.{look}.{resolution}` | `variant`, `codec`, `look`, `resolution` | `['render.comp', 'render.roto', 'render.paint', 'plate', 'precomp', 'render', 'referenceImage']` | `qcio` | `qcio` |
| `flameBatch` | `flameBatch` | `{step}.{application}.{variant}.batch` | `step`, `application` | - | - | - |
| `flameClip` | `flameClip` | `{step}.{application}.{batchVariant}.{renderType}.{renderVariant}.clip` | `step`, `application` | - | - | - |
| `gaussianSplattingTraining` | `gaussianSplattingTraining` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `environment` | `layout` |
| `geometry.cache` | `geometry.cache` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | - | - |
| `geometry.houdini` | `geometry.houdini` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `modeling`, `environment`, `setDressing` | `rigging`, `shading`, `layout`, `fx`, `lighting` |
| `geometry.usd` | `geometry.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `modeling`, `environment`, `setDressing` | `rigging`, `shading`, `layout`, `fx`, `lighting` |
| `geometry` | `geometry` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `modeling`, `environment`, `setDressing` | `rigging`, `shading`, `layout`, `fx`, `lighting` |
| `golaemAsset` | `golaemAsset` | `{instanceName}.{variant}.{part}` | `instanceName` | `workfile` | `cfx` | `lighting` |
| `golaemLayout` | `golaemLayout` | `{instanceName}.{variant}.{part}` | `instanceName` | `workfile` | `cfx` | `lighting` |
| `golaemSimCache` | `golaemSimCache` | `{instanceName}.{variant}.{part}` | `instanceName` | `workfile` | `cfx` | `lighting` |
| `golaemUsd` | `golaemUsd` | `{step}.{instanceName}.{variant}` | `step`, `instanceName` | `workfile` | `ani` | `cfx` |
| `groom.cache` | `groom.cache` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | - | - |
| `groom.houdini` | `groom.houdini` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `creaturefx` | `creaturefx`, `fx` |
| `groom.usd` | `groom.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `creaturefx` | `shading`, `fx`, `lighting` |
| `groom` | `groom` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `creaturefx` | `shading`, `fx`, `lighting` |
| `haroldHDA` | `haroldHDA` | `{instanceName}.{step}.{part}.{variant}` | `instanceName`, `step` | `HDA` | `creatureFx`, `fx` | `lighting` |
| `instancer.cache` | `instancer.cache` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | - | - |
| `instancer.houdini` | `instancer.houdini` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `fx`, `environment`, `cfx` | `fx`, `environment`, `cfx` |
| `instancer.usd` | `instancer.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `setDressing`, `creatureFx`, `fx` | `fx`, `lighting` |
| `instancer` | `instancer` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `setDressing`, `creatureFx`, `fx` | `fx`, `lighting` |
| `layout.usd` | `layout.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `lay`, `ani`, `env`, `fx` | `lay`, `ani`, `env`, `fx`, `lig` |
| `lensDistortion` | `lensDistortion` | `{instanceName}` | `instanceName` | - | `cmm` | `layout`, `compositing` |
| `lightRig.usd` | `lightRig.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `shading`, `lighting` | `lighting` |
| `lightRig` | `lightRig` | `{lod}.{variant}.{part}` | - | `workfile` | `shading`, `lighting` | `lighting` |
| `lightTexture` | `lightTexture` | `{lightTextureType}.{name}.{variant}.{lod}` | `lightTextureType`, `name` | - | - | - |
| `lightTexture_iteration` | `lightTexture_iteration` | `{lightTextureType}.{name}.{variant}.{lod}_v{versionMajor}_iteration` | `lightTextureType`, `name`, `versionMajor` | - | - | - |
| `lookdev.usd` | `lookdev.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step` | - | `shading` | `animation`, `creatureFx`, `fx`, `lighting` |
| `lookdev` | `lookdev` | `{lod}.{variant}.{part}` | - | `workfile` | `shading` | `animation`, `creatureFx`, `fx`, `lighting` |
| `materialLibrary` | `materialLibrary` | `{step}.{instanceName}.{part}.{variant}` | `step`, `instanceName` | - | - | - |
| `materialTemplate` | `materialTemplate` | `{variant}.{name}` | `variant` | - | - | - |
| `materials` | `materials` | `{lod}.{variant}.{part}` | - | `workfile` | `shading` | `animation`, `creatureFx`, `fx`, `lighting` |
| `mobuCharacterPreset` | `mobuCharacterPreset` | `{instanceName}.{variant}` | `instanceName` | - | `mocap` | `mocap` |
| `mocapRig` | `mocapRig` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `rigging` | `animation`, `layout` |
| `movie` | `movie` | `{name}.{variant}` | `name`, `variant` | - | - | - |
| `nukeWriteProfile` | `nukeWriteProfile` | `{step}.{name}` | `step`, `name` | - | - | - |
| `objectAssignments` | `objectAssignments` | `{lod}.{variant}.{part}` | - | `workfile`, `['materials', 'objectAttributes']` | `modeling`, `texture`, `rigging`, `shading`, `fx`, `creatureFx`, `lighting` | `animation`, `creatureFx`, `fx`, `lighting` |
| `objectAttributes` | `objectAttributes` | `{lod}.{variant}.{part}` | - | `workfile` | `modeling`, `texture`, `rigging`, `shading`, `fx`, `creatureFx`, `lighting` | `animation`, `fx`, `creatureFx`, `lighting` |
| `ocioConfig` | `ocioConfig` | `{variant}` | - | - | - | - |
| `paintLayer` | `paintLayer` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `part`, `lod` | `workfile` | `concept`, `mattePainting`, `environment` | `lighting`, `compositing` |
| `paintLayerExportSettings` | `paintLayerExportSettings` | `{step}.{name}.{variant}` | `step`, `name` | - | - | - |
| `paintLayerStack` | `paintLayerStack` | `{step}.{instanceName}.{part}.{lod}` | `step`, `instanceName`, `part`, `lod` | - | - | - |
| `particles.cache` | `particles.cache` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | - | - |
| `particles.houdini` | `particles.houdini` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `creatureFx`, `fx` | `fx`, `lighting` |
| `particles.usd` | `particles.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `creatureFx`, `fx` | `fx`, `lighting` |
| `particles` | `particles` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `creatureFx`, `fx` | `fx`, `lighting` |
| `plate` | `plate` | `{element}.{colorspace}.{distortion}.{variant}` | `element`, `colorspace`, `distortion` | - | `production` | `cameraMatchMove`, `bodyMatchMove`, `animation`, `layout`, `compositing`, `roto` |
| `plateBundle` | `plateBundle` | `{instanceName}.{variant}` | `instanceName` | - | `cmm`, `layout` | `animation`, `bodyMatchMove`, `cfx`, `compositing`, `fx`, `layout`, `lighting` |
| `plate_iteration` | `plate_iteration` | `{element}.{colorspace}.{distortion}.{variant}_v{versionMajor}_iteration` | `element`, `colorspace`, `distortion`, `versionMajor` | - | `production` | `cameraMatchMove`, `bodyMatchMove`, `animation`, `layout`, `compositing`, `roto` |
| `precomp` | `precomp` | `{step}.{variant}.{name}.{part}` | `step`, `variant`, `name`, `part` | `workfile` | - | - |
| `precomp_iteration` | `precomp_iteration` | `{step}.{variant}.{name}.{part}_v{versionMajor}_iteration` | `step`, `variant`, `name`, `part`, `versionMajor` | - | - | - |
| `referenceImage` | `referenceImage` | `{element}.{colorspace}.{distortion}.{variant}` | `element`, `colorspace`, `distortion` | - | - | - |
| `referenceOffline` | `referenceOffline` | `{step}.{variant}.{part}` | `step`, `variant`, `part` | - | - | - |
| `render.comp` | `render.comp` | `{variant}.{name}` | `variant` | `workfile` | `comp` | `comp` |
| `render.comp_iteration` | `render.comp_iteration` | `{variant}.{name}_v{versionMajor}_iteration` | `variant`, `versionMajor` | - | `comp` | `comp` |
| `render.flame` | `render.flame` | `{batchVariant}.{renderType}.{renderVariant}` | - | - | `comp` | `comp` |
| `render.paint` | `render.paint` | `{element}.{distortion}.{variant}.{name}` | `element`, `distortion` | `workfile` | `paint` | `comp` |
| `render.paint_iteration` | `render.paint_iteration` | `{element}.{distortion}.{variant}.{name}_v{versionMajor}_iteration` | `element`, `distortion`, `versionMajor` | - | `paint` | `paint` |
| `render.roto` | `render.roto` | `{element}.{distortion}.{variant}.{name}` | `element`, `distortion` | `workfile` | `roto` | `comp` |
| `render.roto_iteration` | `render.roto_iteration` | `{element}.{distortion}.{variant}.{name}_v{versionMajor}_iteration` | `element`, `distortion`, `versionMajor` | - | `roto` | `roto` |
| `render` | `render` | `{step}.{variant}.{name}.{part}` | `step`, `variant`, `name`, `part` | `workfile` | - | - |
| `render_iteration` | `render_iteration` | `{step}.{variant}.{name}.{part}_v{versionMajor}_iteration` | `step`, `variant`, `name`, `part`, `versionMajor` | - | - | - |
| `rerack` | `rerack` | `{element}.{variant}` | `element`, `variant` | - | `production` | `cameraMatchMove`, `bodyMatchMove`, `animation`, `layout`, `compositing`, `roto` |
| `retime` | `retime` | `{instanceName}` | `instanceName` | `workfile` | `cmm`, `layout`, `comp` | `animation`, `bodyMatchMove`, `cfx`, `compositing`, `fx`, `layout`, `lighting` |
| `rig` | `rig` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `rigging` | `animation`, `layout` |
| `rigModule` | `rigModule` | `{application}.{applicationVersion}.{project}.{category}.{rigType}` | `application`, `applicationVersion`, `project`, `category`, `rigType` | - | `rigging` | `rigging` |
| `rigStructure` | `rigStructure` | `{application}.{applicationVersion}.{project}.{category}.{rigType}` | `application`, `applicationVersion`, `project`, `category`, `rigType` | `rigModule` | `rigging` | `rigging` |
| `scheduledSync` | `scheduledSync` | `{name}.from{sourceSite}.to{destinationSite}` | `sourceSite`, `destinationSite` | - | - | - |
| `shotAssembly` | `shotAssembly` | `{name}.{step}.{variant}` | `name` | - | `lighting` | `lighting` |
| `shotDescription` | `shotDescription` | `{name}` | `name` | - | - | - |
| `skinBinding.usd` | `skinBinding.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `rigging` | `shading`, `layout`, `fx`, `lighting` |
| `slicedAudio` | `slicedAudio` | `{step}.{variant}.{part}` | `step`, `variant`, `part` | - | - | - |
| `sopGraph` | `sopGraph` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName` | - | `creatureFx`, `fx` | `fx`, `lighting` |
| `studiolib` | `studiolib` | `{step}.{instanceName}.{part}.{variant}` | `step`, `instanceName` | - | `bodyMatchMove`, `layout`, `animation` | `layout`, `animation` |
| `techCheckConfigs` | `techCheckConfigs` | `{step}.{applicationName}.{name}` | `step`, `applicationName` | - | - | - |
| `techCheckResults` | `techCheckResults` | `{step}.{applicationName}.{instanceName}.{part}.{variant}.{lod}` | `step`, `applicationName` | `workfile` | - | - |
| `textureBundle` | `textureBundle` | `{instanceName}.{name}` | `instanceName` | - | `texturing` | `shading` |
| `textureBundle2` | `textureBundle2` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `texturing` | `shading` |
| `toolPackage` | `toolPackage` | `{step}.{applicationName}.{name}` | `step`, `applicationName`, `name` | - | - | - |
| `trackers2d` | `trackers2d` | `{step}.{applicationName}.{variant}` | `step`, `applicationName` | `workfile` | `cmm`, `compositing` | `cmm`, `compositing` |
| `transform` | `transform` | `{instanceName}.{variant}.{part}` | - | - | `bodyMatchMove`, `layout`, `animation`, `creatureFx`, `fx` | `layout`, `animation`, `creatureFx`, `fx`, `lighting` |
| `turntableAssetsConfigs` | `turntableAssetsConfigs` | `{name}` | `name` | - | - | - |
| `turntableBundleSettings` | `turntableBundleSettings` | `{name}` | `name` | - | - | - |
| `usdLayer` | `usdLayer` | `{step}.{variant}.{layerName}` | `step` | - | `bodyMatchMove`, `layout`, `animation`, `creatureFx`, `fx`, `lighting` | `lighting` |
| `usdLayerStack` | `usdLayerStack` | `{step}.{variant}` | - | - | - | - |
| `usdLighting` | `usdLighting` | `{step}.{variant}` | `step` | - | `lighting` | `lighting` |
| `usdManifest` | `usdManifest` | `{variant}` | - | - | - | - |
| `usdManifestTemplate` | `usdManifestTemplate` | `{variant}` | - | - | - | - |
| `usdOvr.animCache` | `usdOvr.animCache` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | `workfile` | `layout`, `animation`, `creatureFx`, `fx` | `layout`, `animation`, `creatureFx`, `fx`, `lighting` |
| `usdOvr.attrs` | `usdOvr.attrs` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | `workfile` | `all` | `all` |
| `usdOvr.groom` | `usdOvr.groom` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | `workfile` | `layout`, `animation`, `flo`, `creatureFx` | `animation`, `flo`, `creatureFx`, `fx`, `lighting` |
| `usdOvr.uvs` | `usdOvr.uvs` | `{step}.{instanceName}.{part}.{variant}.{lod}.{uvset}` | `step`, `instanceName`, `lod`, `uvset` | `workfile`, `geometry` | `texturing` | `shading`, `rigging`, `layout`, `fx`, `lighting` |
| `usdOvr` | `usdOvr` | `{step}.{variant}.{name}` | `step` | `workfile` | `bodyMatchMove`, `layout`, `animation`, `creatureFx`, `fx` | `layout`, `animation`, `creatureFx`, `fx`, `lighting` |
| `usdPayloadPackage` | `usdPayloadPackage` | `{instanceName}.{step}.{variant}` | `instanceName`, `step` | - | - | - |
| `usdRenderSettings` | `usdRenderSettings` | `{variant}` | - | - | - | - |
| `usdSublayer` | `usdSublayer` | `{step}.{variant}.{layerName}` | `step` | `workfile` | - | - |
| `usdTransform` | `usdTransform` | `{step}.{instanceName}.{part}.{variant}` | `step` | - | `bodyMatchMove`, `layout`, `animation`, `creatureFx`, `fx` | `layout`, `animation`, `creatureFx`, `fx`, `lighting` |
| `uvs.usd` | `uvs.usd` | `{step}.{instanceName}.{lod}.{variant}.{part}.{uvset}` | `instanceName`, `lod`, `uvset`, `step` | `workfile`, `geometry.usd` | `modeling`, `texturing`, `environment`, `setDressing` | `shading`, `rigging`, `layout`, `fx`, `lighting` |
| `uvs` | `uvs` | `{instanceName}.{lod}.{variant}.{part}.{uvset}` | `instanceName`, `lod`, `uvset` | `workfile`, `geometry.usd` | `modeling`, `texturing`, `environment`, `setDressing` | `shading`, `rigging`, `layout`, `fx`, `lighting` |
| `vdbass` | `vdbass` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | - | `fx` | `fx`, `lighting` |
| `volume.cache` | `volume.cache` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | - | - |
| `volume.houdini` | `volume.houdini` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `fx` | `fx`, `lighting` |
| `volume.usd` | `volume.usd` | `{step}.{instanceName}.{part}.{variant}.{lod}` | `step`, `instanceName`, `lod` | - | `creatureFx`, `fx` | `fx`, `lighting` |
| `volume` | `volume` | `{instanceName}.{lod}.{variant}.{part}` | `instanceName`, `lod` | `workfile` | `fx` | `fx`, `lighting` |
| `volume2` | `volume2` | `{step}.{instanceName}.{lod}.{variant}.{part}` | `step`, `instanceName`, `lod` | `workfile` | `fx` | `fx`, `lighting` |
| `workfile` | `workfile` | `{step}.{applicationName}.{name}` | `step`, `applicationName` | - | - | - |
| `workfileChunk` | `workfileChunk` | `{step}.{applicationName}.{variant}.{name}` | `step`, `applicationName` | - | - | - |
| `workfileContextOptions` | `workfileContextOptions` | `{step}.{applicationName}.{variant}` | `step`, `applicationName`, `variant` | - | - | - |
| `workfileTemplate` | `workfileTemplate` | `{step}.{applicationName}.{variant}` | `step`, `applicationName`, `variant` | - | - | - |

## Flow descriptions

First line of each flow's `documentation`. Read the full text via `PublishFlow(name).documentation`.

- `HDA`: HDA (Houdini Digital Asset) is a tool created in Houdini with some
- `animatedSkeleton`: Baked animation for a mocap skeleton with information being saved at every
- `animation.atom`: A set of animation curves for assets. Useful to recreate the animation scene.
- `animation.picker`: a picker of animation created from MGPicker
- `animation`: A set of animation curves for assets. Useful to recreate the animation scene.
- `arnoldSceneSource`: An arnoldSceneSource (ass file) is a scene or an asset that can contain geometry, shaders,
- `assetAssembly`: A json file containing all assets and all their components to be
- `assetDescription`: A list of assets to be loaded when working on an asset.
- `assetPackageAssembly`: A json file containing the publish data of an asset to be used by the asset packager
- `camera.atom`: A set of animation curves for Camera. Useful to recreate the animation.
- `camera.usd`: Representation of a camera.
- `camera`: Representation of a camera.
- `cameraRig`: A cameraRig containing the camera(s) and the controls to manipulate them.
- `colorCorrect`: A colorCorrect file doesn't have any dependencies. We just want to be sure that
- `config.rdo`: Rodeo's Custom Cascading Config Published file flow
- `crowd.usd`: USD Skel crowd payload.
- `customData`: A custom data to be publish in the pipeline
- `deformedGeometry.cache`: A temporary file that is used as a cache for a complex process.
- `deformedGeometry.houdini`: Baked animation for a geometry with information being saved at every frame or
- `deformedGeometry.usd`: Baked animation for a geometry with information being saved at every frame or
- `deformedGeometry`: Baked animation for a geometry with information being saved at every frame or
- `delivery`: Flow for deliveries
- `flameBatch`: A flame batch (AKA batch setup) is stored as a file (.batch) and a folder (same name but no extension).
- `flameClip`: A flame clip (AKA open clip) is stored as a single file (.clip).
- `gaussianSplattingTraining`: Flow for gaussian spatting training data as per https://colmap.github.io/format.html
- `geometry.cache`: A temporary file that is used as a cache for a complex process.
- `geometry.houdini`: A geometry containing topology, point positions, hierarchy and attributes.
- `geometry.usd`: A geometry containing topology, point positions, hierarchy and attributes.
- `geometry`: A geometry containing topology, point positions, hierarchy and attributes.
- `golaemAsset`: A number of files proper to Golaem Crowd to define an asset usable in a crowd.
- `golaemLayout`: Golaem crowd layout files (*.gscl).
- `golaemSimCache`: A number of files proper to Golaem Crowd to define an simulation cache of a crowd.
- `golaemUsd`: A usd file containing a Golaem Crowd cache.
- `groom.cache`: A temporary file that is used as a cache for a complex process.
- `groom.houdini`: A groom is a set of guide curves that are interpolated at render time to crate fur or hair.
- `groom.usd`: A groom is a set of guide curves that are interpolated at render time to crate fur or hair.
- `groom`: A groom is a set of guide curves that are interpolated at render time to crate fur or hair.
- `haroldHDA`: To render hair, we do the groom in Houdini and render in Katana.
- `instancer.cache`: A temporary file that is used as a cache for a complex process.
- `instancer.houdini`: Instancing pointcloud, baked on time samples. Can be
- `instancer.usd`: Instancing pointcloud, baked on time samples. Can be
- `instancer`: Instancing pointcloud, baked on time samples. Can be
- `layout.usd`: Layout is often used on assembly assets. It allows an artist to build a big
- `lensDistortion`: Lens distortion data.
- `lightRig.usd`: Lights for a shot or for an asset, like the headlights of a car.
- `lightRig`: Lights for a shot or for an asset, like the headlights of a car.
- `lightTexture`: An image used to map on a light (dome, quad, etc.) or on geo (projection)
- `lightTexture_iteration`: An image used to map on a light (dome, quad, etc.) or on geo (projection)
- `lookdev.usd`: A bake result containing look, shaders, and material assignation data.
- `lookdev`: A bake result containing look, shaders, and material assignation data.
- `materialLibrary`: Material library files (textures, metadata files, icons etc.) that can be used to build automatic
- `materialTemplate`: A set of shading nodes connected together, ready to be updated with
- `materials`: A number of shading trees that can be applied to objects in conjunction with
- `mobuCharacterPreset`: JSON preset file for storing Motionbuilder (character) preset values.
- `mocapRig`: A mocap rig containing the geometry and the controls to manipulate it.
- `movie`: Flow for movie files.
- `nukeWriteProfile`: A profile used by the WriteRdo node inside Nuke.
- `objectAssignments`: A number of rules that determine which Material or objectAttribute should
- `objectAttributes`: A number of attribute overrides that can be applied to objects in conjunction
- `ocioConfig`: An OpenColorIO configuration file defining all the colorspaces
- `paintLayer`: A paint layer used in 2D or in a projection setup, can be animated or not.
- `paintLayerExportSettings`: A json file containing the export settings of paint layer bundle.
- `paintLayerStack`: A json file containing the layered published files of a paint layer bundle.
- `particles.cache`: A temporary file that is used as a cache for a complex process.
- `particles.houdini`: Particles pointclouds, baked on time samples. Can be
- `particles.usd`: Particles pointclouds, baked on time samples. Can be
- `particles`: Particles pointclouds, baked on time samples. Can be
- `plate`: # See https://confluence.rodeofx.com/display/DT/2D+-+Plate+publishes+spec
- `plateBundle`: Representation of plate dependencies to a camera.
- `plate_iteration`: # See https://confluence.rodeofx.com/display/DT/2D+-+Plate+publishes+spec
- `precomp`: A sequence of files that comes out of a precomp process. Can be a final
- `precomp_iteration`: A sequence of files that comes out of a precomp process. Can be a final
- `referenceImage`: - element:
- `referenceOffline`: # step : The pipeline step where this workfile was done. 'ref'
- `render.comp`: # see https://confluence.rodeofx.com/display/DT/2D+-+2D+Publish+flows+naming
- `render.comp_iteration`: Support flow for rdo_publish_manager iteration on the "render.comp" flow.
- `render.flame`: A sequence of files that comes out of a Flame render process.
- `render.paint`: # See https://confluence.rodeofx.com/display/DT/2D+-+2D+Publish+flows+naming
- `render.paint_iteration`: Support flow for rdo_publish_manager iteration on the "render.paint" flow.
- `render.roto`: # See https://confluence.rodeofx.com/display/DT/2D+-+2D+Publish+flows+naming
- `render.roto_iteration`: Support flow for rdo_publish_manager iteration on the "render.roto" flow.
- `render`: A sequence of files that comes out of a render process. Can be a final
- `render_iteration`: Support flow for rdo_publish_manager iteration on the "render" flow.
- `rerack`: A representation of a 2D transform
- `retime`: Representation of a retime
- `rig`: A rig containing the geometry and the controls to manipulate it.
- `rigModule`: contains any data files, commonly called rig plugins, necessaries to the building
- `rigStructure`: contains any data files, commonly called rig plugins, necessaries to the building
- `scheduledSync`: A list of folder/frequency to watch for automated sync.
- `shotAssembly`: A json file containing all assets and all their components to be
- `shotDescription`: A list of assets to be loaded when working on a shot.
- `skinBinding.usd`: UsdSkel skin binding data.
- `slicedAudio`: # step : The pipeline step where this workfile was done. 'ref'
- `sopGraph`: Houdini SOP compiled graphs, used with Husk procedural (hair, etc).
- `studiolib`: Studiolib export files for poses and/or animations.
- `techCheckConfigs`: Tech checks config files. Typically a YAML file using a simple syntax to define
- `techCheckResults`: Tech checks results.
- `textureBundle`: Texture files that can be used in a material.
- `textureBundle2`: Texture files that can be used in a material.
- `toolPackage`: Allows users to publish tools as packages.
- `trackers2d`: Set of 2 dimensional trackers related to a camera.
- `transform`: Most of the time, we need to load the Geometry and the Transform, or the
- `turntableAssetsConfigs`: Metadata file containing informations about asset(s) instance(s) used within all turntable bundles
- `turntableBundleSettings`: List all settings/values necessary, to recreate the turntable.
- `usdLayer`: This file is the combined Output for a specific department for ingestion into the Contexts usdLayerStack.
- `usdLayerStack`: A usd file that gathers multiple publishes as sublayers and possibly
- `usdLighting`: A usd file that can contain lighting data for rendertime
- `usdManifest`: A usd file that lists the content of a shot or asset. This is usually
- `usdManifestTemplate`: A template USD file for creating usdManifests for a shot or asset.
- `usdOvr.animCache`: Baked sparse animation for geometry with information being saved at every frame or
- `usdOvr.attrs`: This publish like all usdOvr.* flows expects the prim it is editing/adding data for to be defined
- `usdOvr.groom`: This is for in shot animated groom/curve publishes
- `usdOvr.uvs`: UV published map data for usd.
- `usdOvr`: This is a custom layer, crafted manually or inside of the automated
- `usdPayloadPackage`: A USD file that gathers multiple publishedFiles (parts, lods, variants)
- `usdRenderSettings`: A usd file that can contain render settings to be baked into the usdLayerStacks
- `usdSublayer`: For custom data publish, when a pipeline step need to export "all-encompassing" data for a specific shotgun entity,
- `usdTransform`: This is a USD file containing only transform information. This can be
- `uvs.usd`: A hierarchical container of UVs data alone and nothing else.
- `uvs`: A hierarchical container of UVs data alone and nothing else.
- `vdbass`: To export VDB caches to lighting, we need to convert them to ass
- `volume.cache`: A temporary file that is used as a cache for a complex process.
- `volume.houdini`: Particles pointclouds, Instancing pointclouds, baked on time samples. Can be
- `volume.usd`: Volume USD flow config.
- `volume`: Particles pointclouds, Instancing pointclouds, baked on time samples. Can be
- `volume2`: We need this new version of the volumes for the usd pipeline where a "step" token is required
- `workfile`: A working file from which some published work occured.
- `workfileChunk`: A workfileChunk is a section of a workfile that is published on its own.
- `workfileContextOptions`: A workfileContextOptions is a json file that contain solaris
- `workfileTemplate`: A workfileTemplate is a workfile that is meant to be updated automatically
