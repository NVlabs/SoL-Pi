# Films made with code

`w10-code` renders films written as Canvas or Three.js code, with a NumPy soundtrack. It shares its launcher, video decoder and frame sampler with the Blender workflow `w10`. Only `w10-code` registers `preview` and `deliver`; `w10` keeps `chain_start`, `look` and `blender`.

## Copy the example

Install the Python and Node.js dependencies described in [Manual setup](MANUAL_SETUP.md#install), including Three.js (`npm ci`). You also need a Chromium that Playwright can use, and FFmpeg and FFprobe on `PATH` with libx264 and AAC. The server runs the project's Python code, so use only projects you trust.

```sh
project=$(mktemp -d)
cp -R examples/orrery/inputs examples/orrery/outputs "$project/"
bin/solstudio w10-code --workspace "$project" --render
```

`--render` rebuilds everything from source and prints the measurements as JSON. The results are in the project's `outputs/film/`. Leave that directory to Studio. To reproduce a film in the same environment, copy only the sources under `inputs/` and `outputs/`, without media or caches.

## Set up a project

| File | Written by | Content |
| --- | --- | --- |
| [inputs/timeline.json](../examples/orrery/inputs/timeline.json) | You | Width, height, integer frame rate, frame count, sample rate and shared events. Width and height must be even, and the number of audio samples must be an integer. |
| [outputs/scene.mjs](../examples/orrery/outputs/scene.mjs) | You | The default export takes the canvas and the timeline and returns a function that draws by second and frame number. Time is absolute and starts at 0. Previews can skip frames. |
| [outputs/score.py](../examples/orrery/outputs/score.py) | You | `score(t, timeline)` takes a NumPy vector in seconds and the timeline and returns a stereo sample matrix. 44100 and 48000 Hz are supported. |
| `inputs/level.json` | Studio | Optional absolute gain in dB, 0 by default. Saved after a successful level change. |
| `outputs/film/` | Studio | `final.mp4`, `silent.mp4` with the same picture and no sound, and `receipt.json`. |

The browser serves only the in-memory scene, the Three.js core module and the timeline. Create images and geometry in code. Fix random seeds and make each time point draw the same way every time. Results can differ between browsers, GPUs and encoder versions.

## Make a film, then change it

Run the Pi extension [studio-film.js](../ext/studio-film.js) in the project directory, or connect an MCP client to `bin/solstudio w10-code --workspace /path/to/project`. The [studio-film guide](../workflows/engineering/skills/studio/studio-film/SKILL.md) is optional.

1. `preview()` samples up to eight frames from the scene. The soundtrack does not have to be ready. Check the camera, lighting, occlusion and composition.
2. `deliver()` finishes picture and sound. It checks the muxed video data, the display time of each frame, the AAC sample count, peak and RMS, then decodes the finished film into one sheet of sampled frames. These measurements do not replace watching and listening.
3. `deliver(gain_db=-6)` sets the soundtrack to −6 dB relative to the source signal in one call. Setting −6 again does not add up. To go 3 dB lower from there, pass −9. After changing the soundtrack code, call `deliver()`.
4. After changing the scene or the timeline, call `deliver()` again. To force a full render, use `deliver(fresh=true)`.

Within one process, Studio remembers the picture's last confirmed dependencies and the digest of the silent file. It renders everything again if the scene, timeline, capture code, Three.js module, browser or encoder changes, or if the silent file is missing or damaged. A restart also requires a new render; the receipt on disk is for review and does not allow reuse by itself.

When only the sound changes, Studio rebuilds the soundtrack and AAC, copies the existing H.264 stream and checks the encoded data and timestamps. It then returns measurements only, and adds an image if the film is almost silent, completely still or peaks too high. A failed build returns an error and stops reuse. The previous film may still be on disk, so rely on the status of the current call.

## Tests and design source

`npm run test:film` tests the browser, sound, invalidation after changes, restarts and the Pi extension. It runs in a temporary directory without model calls. `npm test` runs the full suite.

The short guide and shared scaffold are inspired by [NVlabs Nanolize](https://github.com/NVlabs/nanolize). This profile uses Studio's own scene interface, browser driver, soundtrack interface and checks, and needs no external skill.
