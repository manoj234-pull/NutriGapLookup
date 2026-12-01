"use strict";
const sourceLink=(url,label)=>`<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)}</a>`;
function renderEvidence(data){
 const v=data.verification;
 if(!v)return;
 // Keep each recorded day together, with expandable food details inside.
 const foodDetail=f=>`<details class="food-evidence"><summary>${esc(f.food)} · ${num(f.grams)} ${f.grams==null?'':'g'}${f.estimated?' · estimated amount':''}</summary><p>${sourceLink(f.source_url,'USDA food record '+f.fdc_id)} · ${esc(f.source_type)} · ${esc(f.source_release)}</p>${f.entered_amount?`<p>Entered: ${num(f.entered_amount.quantity)} ${esc(f.entered_amount.label)}. Conversion: ${num(f.entered_amount.grams_per_unit)} grams per unit.</p>`:''}<div class="table-wrap"><table><thead><tr><th>Nutrient</th><th>USDA value per 100 g</th><th>Amount contributed</th></tr></thead><tbody>${Object.keys(names).map(k=>`<tr><td>${names[k]}</td><td>${nutrientNum(f.per_100g[k])} ${units[k]}</td><td>${nutrientNum(f.contributions[k])} ${units[k]}${f.per_100g[k]==null?' · no value in this source record':f.grams==null?' · amount unknown':''}</td></tr>`).join('')}</tbody></table></div></details>`;
 const foods=[...new Set(v.foods.map(f=>f.day))].sort((x,y)=>Number(x)-Number(y)).map(day=>`<details class="day-evidence"><summary>Day ${esc(day)}</summary>${v.foods.filter(f=>f.day===day).map(foodDetail).join('')}</details>`).join('');
 const protein=v.protein_rule;
 const refs=v.references.map(r=>`<li>${sourceLink(r.source_url,names[{iron:'IRON',folate:'FDFE',vitamin_b12:'VB12'}[r.nutrient]]+' reference')}: ${num(r.value)} ${esc(r.unit)} · ages ${r.age_min_years}–${r.age_max_years}</li>`).join('');
 $('summary').insertAdjacentHTML('beforeend',`
 <details class="summary evidence" id="calculation-evidence"><summary>Sources and calculation</summary>
 <p>Use this section to check the food values and nutrition references behind the results.</p>
 <p>We calculate nutrients for the amount of each food entered, add them for each day, and compare the available daily average with the age-based reference. A possible gap is the amount below that reference.</p>
 <p>${v.passed?'The recorded amounts and calculations passed the automatic checks. Please confirm that the selected foods and portions match what was eaten.':'The calculation checks found a mismatch. The comparison is withheld until it is checked.'}</p>
 <h3>Nutrition references</h3><ul>${refs}</ul><p>${sourceLink(protein.factor_source,'Protein reference')} · ${sourceLink(v.macro_rules.conversion_source,'How energy from carbohydrate, protein and fat is calculated')}</p>
 <h3>Food-by-food values</h3><p>Open a food under each day to see its nutrition values and source.</p>${foods}</details>
 <section class="summary" id="review-card"><label for="feedback-comment">Clinician’s comments</label><textarea id="feedback-comment" maxlength="2000" rows="3" placeholder="Enter comments — saved automatically."></textarea><span id="feedback-status" role="status" aria-live="polite"></span></section>`);
 const box=$('feedback-comment'),status=$('feedback-status');
 box.value=data.clinician_comment||'';
 let saved=box.value,timer,saving=false;
 // Save free text as a comment, never as an approval or failure label.
 async function saveComment(){
  if(saving||box.value===saved)return;
  const value=box.value;saving=true;status.textContent='Saving…';
  try{await api('/api/patient/feedback',{patient_id:data.patient.id,report_id:data.report_id,decision:'comment_only',category:'other',comment:value,operation_id:crypto.randomUUID()});saved=value;data.clinician_comment=value;status.textContent='Saved';}
  catch(error){status.textContent='Not saved. Click outside the box to retry.';}
  finally{saving=false;if(box.value!==saved&&status.textContent==='Saved')saveComment();}
 }
 box.oninput=()=>{clearTimeout(timer);status.textContent='Unsaved';timer=setTimeout(saveComment,700)};
 box.onblur=()=>{clearTimeout(timer);saveComment()};
}
