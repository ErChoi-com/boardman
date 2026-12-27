# Writing an ADC recipe

You write one chip's ADC recipe: a JSON file that says, for each section of the ADC, which version the chip
has, which register bits it uses, and where in ST's reference manual that is written. You choose; no script
chooses for you. The checker only tells you what does not fit.

Never edit `BoardmanAdc.cs`, `sections.json`, `check_recipe.py` or `build.py`. If the chip has something no
version describes, say so in the recipe (below) and in your report: do not pick the nearest version.

## What you get

- the chip, its SVD file (path under `modelgen/dl`) and the SVD's name for the ADC block;
- the reference manual as text, `/home/user/dl/st_rm/txt/<name>.txt`, and the name to cite it by: ST's
  `RMnnnn` (file `rmnnnn.txt`), or for another maker `<CHIP>_RM` (file `<chip>_rm.txt`, e.g. `PY32F030_RM`);
- `modelgen/adc/sections.json`: the sections, their versions, the fields each version needs, and for each
  version a `tell` line saying how to recognise it in the manual;
- `modelgen/adc/recipes/stm32f103.json`, an example of the file format only. Another chip's choices say
  nothing about yours.

## Tools

Run every look-up through the logger, so the look-ups can be counted:

    T=modelgen/adc/tools; LOG=<your log file>
    $T/look.sh $LOG svd_list <svd file> <block>      # the block's registers, resets and fields
    $T/look.sh $LOG bitpage <manual.txt> ADCAL ADEN  # the page of each bit's description
    $T/look.sh $LOG rmfind <manual.txt> '<regex>' 6  # lines that match, with their page and context

The page numbers are the printed ones ("292/1023" in the footer is p.292); cite those. A figure is cited as
`Fig.N` (ST) or `图 N-M` (Puya), on the page where the figure is.

## Steps

1. List the block with `svd_list`. Every register in it goes into `registers` with its offset and reset value,
   with the name the SVD gives it, without the `ADC_` prefix. A register listed twice at one offset (two
   views of one register) goes in once.
2. For each section in `sections.json`, read the manual's ADC chapter where it describes that behaviour. Pick
   the version whose `tell` matches what the manual says. Give every field the version `needs` (and the
   `optional` ones the chip has) in `fields` as `[register, first bit, width]`. The role names (`DMA_EN`,
   `DR_DATA`, `CHSELR`) are the ones in `sections.json`; for every other field, use the SVD's name.
3. Fill the keys the section lists (`keys`) from the manual. When the manual does not settle one and the
   key allows `not_known`, write `not_known`; otherwise leave the key out and say why in the source.
4. Give each section a `source`: the manual, section and page, e.g. `"RM0490 §16.4.3 p.292; ADC_CR ADCAL p.330"`.
   Each flag in `flags` gets its own source. Cite the page where the text is, not the chapter start.
5. Give `size` (the address space the block takes, up to the next ADC or block) with `size_source`, and
   `dma_request`: `{"to": <DMA block in the generated model>, "number": <its request input>, "source": ...}`,
   from the DMA or DMAMUX request table.
6. If a section fits no version, write `{"version": "none_fits", "why": "...", "source": "..."}`. The checker
   will report it; that is the right result, not a failure of yours.
7. List in `not_modelled` each field that switches on something no section covers, and what that is
   (`{"AWDEN": "the analog watchdog"}`): the model warns when firmware sets it.
8. Run the checker and read what it says:

       python3 -I modelgen/adc/check_recipe.py <recipe> modelgen/dl /home/user/dl/st_rm/txt

   - `WRONG: register/field ...`: the recipe disagrees with the SVD. Fix your recipe if you misread; if the
     SVD is what is wrong, keep what the manual says and name the place in `svd_wrong`, with the page:
     `{"SQR1.L": "RM0038 §12.15.10 p.301 (...)"}`, or `"CR.reset"` for a reset value.
   - `WRONG: section ... version ... needs field ...` / `goes only with ...`: the combination you picked does
     not exist. Re-read the manual; if it really is what the chip does, report it as not fitting.
   - `WRONG: ... p.N mentions none of ...` / `§x.y is on p.A-B`: a source points at the wrong page or section.
   - `note:` lines are information, not faults.

## Report

Write, in a few lines: the recipe path; how many look-ups the log holds; each section where you were unsure
and why; each section that fits no version; each checker fault you fixed and what it was.
