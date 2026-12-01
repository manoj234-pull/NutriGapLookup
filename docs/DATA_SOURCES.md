# Sources, attribution and reuse limits

This summarizes source-specific checks recorded October 31–November 1, 2026 in the project registry and manifests. It is not a blanket license or a new legal determination. Clinical applicability and source rights are separate.

## Observed dietary records

**Credit:** CDC, National Center for Health Statistics. National Health and Nutrition Examination Survey 2017–2018, demographics and What We Eat in America dietary files.

- [Cycle documentation](https://wwwn.cdc.gov/nchs/nhanes/search/DataPage.aspx?Component=Dietary&Cycle=2017-2018) and [NCHS data-user agreement](https://www.cdc.gov/nchs/policy/data-user-agreement.html).
- Files: DEMO_J, DR1IFF_J, DR2IFF_J, DR1TOT_J, DR2TOT_J and DRXFCD_J. Exact URLs, retrieval timestamps, sizes and hashes remain in `data/sources/nhanes_2017_2018/manifest.json`.
- Intended use: offline statistical analysis/reporting. Do not identify participants, link to identifiable records or conduct reidentification/disclosure-method research.
- Project transformations select source ages, preserve recorded consumption, calculate totals and conditional comparisons, and derive expected partial outputs. These annotations are not observed diagnoses or outcomes.
- One/two recalls do not establish a seven-day diary. Food codes use cycle-matched FNDDS, not Foundation Foods IDs. Nutrient contributions already represent reported consumption, not per-100-g composition.

## Reference facts and methods

| Credit and primary source | Use | Recorded rights boundary |
|---|---|---|
| NIH Office of Dietary Supplements: [Iron](https://ods.od.nih.gov/factsheets/iron-consumer/), [Vitamin B12](https://ods.od.nih.gov/factsheets/VitaminB12-HealthProfessional/), [Folate](https://ods.od.nih.gov/factsheets/Folate-HealthProfessional/) | Selected reference amounts and units | [ODS FAQ](https://ods.od.nih.gov/HealthInformation/ODS_Frequently_Asked_Questions/): public-domain material with exceptions; no modified fact sheets, protected linked articles or implied endorsement |
| Health Canada: [Macronutrient references](https://www.canada.ca/en/health-canada/services/food-nutrition/healthy-eating/dietary-reference-intakes/tables/reference-values-macronutrients.html) and [reference heights/weights](https://www.canada.ca/en/health-canada/services/food-nutrition/healthy-eating/dietary-reference-intakes/tables.html) | Protein factors and separate guideline-weight comparison | Original arithmetic using selected facts; source tables not redistributed; [Canadian terms](https://www.canada.ca/en/transparency/terms.html) and exceptions apply |
| Health Canada: [Energy equations](https://www.canada.ca/en/health-canada/services/food-nutrition/healthy-eating/dietary-reference-intakes/tables/equations-estimate-energy-requirement.html) | Future energy method; integration unfinished | Original implementation only; no publisher prose, formatted tables, graphics or code copied; [National Academies permissions](https://www.nationalacademies.org/request-rights-and-permissions) remain separate |
| USDA and HHS: [Dietary Guidelines for Americans, 2020–2025](https://www.dietaryguidelines.gov/sites/default/files/2020-12/Dietary_Guidelines_for_Americans_2020-2025.pdf), Appendix 1 | Macronutrient percentage reference facts | Explicitly pinned edition; [policy](https://www.dietaryguidelines.gov/policy-and-links) requests credit and preserves exceptions for third-party material and logos; no report copied |

Exact titles, versions, sections, checked dates, exclusions and required credit are retained in `data/references/source_registry.json`. Shared study reference/method selections do not constitute individual-case approval or clearance for clinical deployment.

## Other material and public packaging

USDA FoodData Central is a separate composition source. Its [API guide](https://fdc.nal.usda.gov/api-guide/) identifies public-domain/CC0 data and requests attribution. The NHANES baseline uses cycle-specific dietary contributions, not Foundation Foods lookup. A retained small USDA source archive supports existing software checks; it does not supply patient histories.

No AAP or WHO content was adopted merely because it was free to read. No protected publisher articles, supplied course handouts, recordings or workbooks should be bundled publicly. Course sources informed the evaluation process; the project supplies original explanations and code.

The compact public package includes derived evaluation artifacts and source manifests; the runnable evaluation notebook is included, while large raw NHANES XPT files and the raw-source preparation appendix remain outside it. Source URLs and hashes permit a separate documented reconstruction when needed. Project code terms do not override third-party terms or imply commercial/clinical permission. Preserve provenance, units, missing fields, version information and derived-label distinctions in downstream copies.


## Additional derived calculations

USDA National Agricultural Library, Food and Nutrition Information Center: [nutrition FAQs](https://www.nal.usda.gov/programs/fnic). The original calculation uses the factual energy factors of 4 kcal/g for carbohydrate, 4 kcal/g for protein and 9 kcal/g for fat to compare recorded food energy shares with the existing approved macronutrient ranges. No protected DRI calculator, publication prose or tables are copied. Results are derived comparisons, not observed clinical outcomes; source nutrient totals and their units remain unchanged. Guideline-reference-weight protein comparisons use the already documented protein rules and are kept separate from the missing measured-weight target.

## Expanded food search - 2026-11-03

The clinical catalog now combines 424 Foundation records (October 2026) with 7,793 SR Legacy records (April 2018), all from USDA FoodData Central under its public-domain/CC0 terms. Search remains local and uses no model calls or API key. Snicker/Snickers, Kit Kat and Twix return explicit source choices; no brand is silently substituted. Source details are available with the calculation evidence. Legacy records are historical reference values, not a claim about the current manufacturer label. Missing values remain unknown. The 300 NHANES pairs are unchanged.


Public package check: USDA CC0 and NCHS statistical-use terms were rechecked November 30, 2026 at the official links above. Required USDA Foundation, SR Legacy and cycle-matched FNDDS food archives are included.
