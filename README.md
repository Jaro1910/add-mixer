# add-mixer

**Make image and video ads on your own computer, with your own AI models.**

add-mixer takes what you have about a product (photos, recordings, a description, a link to the shop) and leads you
card by card to a finished ad: script, voice-over, subtitles, pictures, video clips, music, layout and export.
Everything runs locally and no model is built into the program: you connect the models you want. Nothing is sent
to a cloud unless you switch a step to a provider's API yourself.

![Themes: every theme is shown as a strip of scenes](docs/images/themes.jpg)

## What it does

- **Reads your material.** Photos, videos, audio, PDF, Word documents, subtitles, plain text and web pages. A vision
  model describes what every picture and recording shows.
- **Writes the ad.** A language model writes the script from the facts in your material only: on-screen text,
  voice-over, a picture for every scene and the way each scene is spoken.
- **Uses your own pictures first.** For every scene it proposes your photos and clips. You decide: show a photo as it
  is, use it as a reference for a new picture, or generate from a description. A product photo without a background
  is put into a scenery written for that scene.
- **Speaks, subtitles and scores it.** Voice-over from a described voice or a voice sample, subtitles aligned to the
  recording, music made for the ad.
- **Lays it out.** 90 themes and 180 presets, an editor with layers, 26 overlaid effects, camera moves on photos,
  transitions.
- **Exports** PNG, JPG and WebP for static ads; MP4, WebM, GIF and SRT for video ads, in every size you choose.

Each step is a **card**: you run it, look at the result, correct it and approve it. Approving a card again marks the
later ones as out of date; an earlier version can be brought back without computing anything again.

## Themes and presets

A **theme** is how the ad looks: colours, typefaces, the look of every kind of scene. A **preset** is what the ad
consists of: its scenes, their order and kinds, the sound. You choose them separately, so every theme works with
every preset.

There are 90 themes in 18 categories (modern, muted, neon, nature, elegant, vivid, retro, technical, kids, indie
games, food, beauty, sport, holidays, handmade, business, music, outdoor) and 180 presets in 15 categories. You can
make your own of both, and a brand kit puts your logo, colours and typeface into any theme.

| | |
|---|---|
| ![Neon themes](docs/images/themes-neon.jpg) | ![Themes for children's products](docs/images/themes-kids.jpg) |
| ![Outdoor themes](docs/images/themes-outdoor.jpg) | ![Presets shown in the chosen theme](docs/images/presets.jpg) |

## Models

A model is connected as a **module**: a small server that speaks the program's contract. Modules are installed from
the "Models" screen, which downloads the weights, checks them and makes a separate environment for each. If you
already have the weights or a working environment, you point the installer at them instead.

| Role | Module that comes with the program | Licence of the model |
|---|---|---|
| Language and vision | Gemma 4 31B through Ollama; any OpenAI-compatible or Ollama server | Apache 2.0 |
| Pictures and editing from a reference | Qwen-Image 2.1 | Qwen Research License (see below) |
| Video | WAN 2.2 through ComfyUI | Apache 2.0 |
| Text to speech | VoxCPM2 | Apache 2.0 |
| Transcription | Whisper large-v3 (faster-whisper) | MIT |
| Background removal | BiRefNet | MIT |
| Music | ACE-Step 1.5 | MIT |
| Upscaling | SeedVR2 through ComfyUI | Apache 2.0 |

Every role can be given another model: see [docs/modules.md](docs/modules.md).

### Models through an API

Any role can be served by a provider's model instead of a local one. On the "Models" screen tick "API" next to the
role, choose the provider, type the model's name and your API key. Unticking it brings the local model back.

| Role | Providers |
|---|---|
| Language and vision | OpenAI, Anthropic, Google Gemini, OpenRouter, Groq, Mistral, Cerebras, NVIDIA NIM |
| Pictures and editing from a reference | OpenAI, Google, fal.ai, Replicate |
| Text to speech | ElevenLabs, OpenAI |
| Transcription | OpenAI, Groq, ElevenLabs |
| Video | fal.ai, Replicate, Google |
| Music | ElevenLabs, fal.ai |
| Background removal, upscaling | fal.ai, Replicate |

With API on, what that step works on (texts, pictures, recordings) is sent to the provider, and the provider
charges for it. The key is kept in `endpoints.json` in the user data folder, readable only by you.

**Check the licence of each model yourself before commercial use.** The program shows the licence of a model before
installing it, but it is your responsibility. In particular the weights of Qwen-Image 2.1 are under a non-commercial
research licence.

## Requirements

- Ubuntu (built and checked on 24.04; a Windows package will follow)
- An NVIDIA graphics card. The models decide how much memory is needed: from 5 GB for transcription to two cards of
  about 20 GB for the largest picture and video models. The program loads and unloads models by itself and spreads
  them over the cards you have.
- Disk space for the weights of the models you install

## Install

### The package

Download the `.deb` file from the [Releases page](https://github.com/Jaro1910/add-mixer/releases) and install it:

```
sudo apt install ./add-mixer_0.1.0_amd64.deb
```

The package contains everything the program itself needs: its own Python, [uv](https://docs.astral.sh/uv/) for the
environments of the models, and FFmpeg. Nothing is installed from a terminal afterwards: open the program, go to
"Models" and install a model for every role your ad needs.

### From the source

Needs Node.js 22 or newer, [uv](https://docs.astral.sh/uv/) and FFmpeg in `PATH`.

```
npm install        # once
npm run setup      # once: core environment + interface build
npm start
```

`npm test` runs the automatic tests of the core (they use test modules without a model, kept in
`core/tests/fixtures`). `npm run package` builds the Ubuntu package into `dist/`.
After changing the interface (`app/ui/src`), rebuild it with `npm run build:ui`.

## Making an ad

1. **Models**: install or connect a model for every role the ad needs and choose the active model of each role.
2. **Start screen**: name the project, choose a theme, then a preset.
3. **Cards**, in order: Sources → Product card → Brief → Script → Voice-over → Subtitles → Scene materials →
   Scene images → Scene videos → Music → Editing → Preview → Final. A preset has only the cards it needs.
4. **Final** writes the files into the project folder, under `cards/final/files/`.

"Library" holds brand kits, voices and LoRA files.

User data lives outside the program: `~/.local/share/add-mixer`. Projects are created in `~/AddMixer` unless another
folder is chosen.

## For developers

| Folder | Content |
|---|---|
| `app/electron/` | Electron main process: starts the core, opens the window, draws export frames |
| `app/ui/` | interface (React); translations in `app/ui/src/locales/` (English and Polish) |
| `core/addmixer/` | core in Python: projects, cards, queue, GPU manager, API |
| `core/tests/` | automatic tests |
| `modules/` | modules; each folder with a `manifest.yaml` is one module |
| `data/` | cards, blocks, presets, themes, example photos, industry packs, ad sizes |
| `docs/` | writing modules, presets and themes |

- Writing a module: [docs/modules.md](docs/modules.md). `modules/_common/contract.py` implements the whole contract;
  a module only provides `load`, `unload` and `run`.
- Writing presets and themes: [docs/presets.md](docs/presets.md).

## Licence

Apache 2.0 with the Commons Clause — see [LICENSE](LICENSE). You may use the program (also commercially, to make
ads), change it and share it for free. You may not sell it or offer it as a paid hosted service.

Things that come with the program under their own licences:

- **FFmpeg** in the package is a separate program, a GPL build (it contains libx264). Its licence and the address of
  its source are in the `licenses/ffmpeg` folder of the installed program.
- **Typefaces** bundled for the themes are under the SIL Open Font License; the licences are in `app/licenses/fonts`.
- **Models** are not part of the program. Each has its own licence, shown before it is installed.
