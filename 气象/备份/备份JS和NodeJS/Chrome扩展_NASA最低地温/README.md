# NASA Worldview Brightness Temperature Celsius

Chrome and Firefox extension for `https://worldview.earthdata.nasa.gov/`.

When a `Brightness Temperature` layer's `View Options` panel is open, it reads that panel's left Kelvin threshold minimum, converts it to Celsius with `K - 273.15`, and shows the value by replacing the large `Worldview` title. When the options panel closes, the last Celsius value remains visible until another `Brightness Temperature` threshold is read.

## Install in Chrome

1. Open Chrome and go to `chrome://extensions/`.
2. Turn on `Developer mode`.
3. Click `Load unpacked`.
4. Select this extension folder.
5. Open or refresh NASA Worldview.

## Try it in Firefox

For a temporary development install:

1. Open `about:debugging` in Firefox.
2. Select **This Firefox**.
3. Click **Load Temporary Add-on…**.
4. Select `manifest.json` in this extension folder.
5. Open or refresh NASA Worldview.

Firefox removes temporary add-ons when it closes. For a persistent install in a regular Firefox release, submit the extension to Mozilla Add-ons (AMO), then install the signed `.xpi` Mozilla provides. **Install Add-on From File** does not normally accept an unsigned local package.

For example, `223.2 K` is displayed as `-50.0&deg;C`.
