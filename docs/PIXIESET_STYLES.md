# Bringing Pixieset AI Styles into Accurova Platinum

Pixieset's AI Styles are trained looks applied inside Pixieset's cloud Photo Editor. Pixieset
does not export them as Lightroom presets, XMP develop settings or `.cube` LUTs, so Platinum cannot
download the style itself. Platinum can, however, learn a compatible **3D LUT** from a before/after
example of the same photo and apply it like any other LUT (and include it in a Platinum preset).

## Native Platinum method (recommended)

1. Pick 1-3 representative photos.
2. Export neutral JPEGs from Platinum for them: Develop -> **Reset all** -> Deliver -> JPEG (full size or 2048 px).
3. Apply the Pixieset AI Style (or any Lightroom/cloud look) to those exact exports in Pixieset and download the styled files.
4. In Platinum open **Presets** -> **Learn from before/after...**.
5. Enter a style name, add one or more pairs (**Before** = the neutral Platinum export, **After** = the styled export), keep **Also create a preset in "Learned looks"** ticked, and click **Generate preset**.
6. The new preset appears under **Learned looks** on the Presets page (with a fit error report). Use it in Develop or **Cull -> Batch apply...**; adjust the Amount slider for a subtler mix.

Everything is processed locally; uploads are resized to 1600 px in the browser and never leave this machine.

## Command-line method (same learner)

## Recipe: learn a LUT for one Pixieset style

Do this per style (for example "Warm Concert", "Clean Corporate", "Cinematic Blue").

1. **Pick 1-3 representative photos** with skin tones, highlights, shadows and the colours that
   matter for that style.
2. **Export neutral JPEGs from Platinum** for those photos: open each photo in Develop with all
   sliders at default / Reset all, then Deliver -> export JPEG (full size or a long edge such
   as 2048 px) to a temporary folder. These are the **BEFORE** images.
3. **Apply the Pixieset AI Style** to those exact exports in Pixieset Photo Editor and download
   the styled files. These are the **AFTER** images.
4. From the Accurova Platinum folder, run:

   ```powershell
   .venv\Scripts\python.exe scripts\learn_lut.py --name "Pixieset Warm Concert" ^
     --pair "before1.jpg" "after1.jpg" ^
     --pair "before2.jpg" "after2.jpg" ^
     --out "Pixieset Warm Concert.cube"
   ```

   Use `--size 33` (default) for the smoothest LUT. The script prints the fit error
   (MAE/RMSE out of 255) and writes a standard `.cube` file.
5. In Platinum open **Develop -> LUT -> Import .cube...**, choose the new `.cube`, and set **Amount**
   to taste (100% = full learned look).
6. Optional: click **Save...** next to Presets in Develop, tick **LUT** (and any other groups you
   added such as grain/vignette), and save it as a Platinum preset. Apply it across a shoot with
   **Cull -> Batch apply...**, using the Amount slider.

## What the LUT captures - and what it does not

- **Captured:** global colour grading, tone curves, white-balance shifts, split toning, colour
  mixes and saturation/brightness look - the parts of a Pixieset style that are a colour transform.
- **Not captured:** local AI adjustments Pixieset may apply differently per photo (subject/sky
  masks, skin retouching, background blur, denoise, sharpening, grain texture) or exposure changes
  Pixieset makes per scene. Add flow grain/vignette in the preset if needed, and use per-photo
  exposure/WB in Platinum.
- The result is only as good as the pair alignment: use the same frame, crop and colour-managed
  export for BEFORE and AFTER. If the styled export has a different aspect ratio, the learner
  centre-crops it to match and prints a note.
- Because the BEFORE export comes from Platinum's neutral render, the learned LUT maps **Platinum's base
  look** to the Pixieset style. If your normal workflow already applies a Foundation preset,
  learn on top of that or stack the LUT with it.
