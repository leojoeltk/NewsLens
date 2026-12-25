'use strict';

const $ = (selector) => document.querySelector(selector);
const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';
const escapeHTML = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[ch]);

const state = {
  items: [],
  cmp: [],
  dashboard: {},
  comparisonStatuses: {},
  curId: null,
  researchById: {},
  lastComparison: null,
  lastComparisonId: null,
};

const SAMPLES = [
  {
    title: 'Council backs Blue Line tram',
    src: 'Harbor Ledger',
    text: 'Harbor City Council approved the Blue Line tram expansion on Tuesday, a move supporters hail as a strong step toward cleaner transport. Mayor Elena Marsh said the 12 km extension will cut commute times by 20 percent and create 3000 jobs. The project will cost 480 million dollars and open in 2029. Residents in Eastfield welcome the plan and praise the benefit to families.',
  },
  {
    title: 'Tram vote ignores cost warnings',
    src: 'Metro Watch',
    text: 'Harbor City Council approved the Blue Line tram expansion on Tuesday despite warnings from critics about rising cost and delay. Opposition councillor Raj Verma said the 12 km extension will cost 710 million dollars, a risk to taxpayers. The Harbor Transit Authority admits the project may slip beyond 2029. Residents in Eastfield voiced concern and anger over years of construction disruption.',
  },
  {
    title: 'Council votes 7-4 on tram line',
    src: 'Civic Brief',
    text: 'The Harbor City Council voted 7 to 4 on Tuesday to approve the Blue Line tram expansion. The 12 km extension would connect Eastfield to the central station, according to the Harbor Transit Authority. Officials estimate a budget of 480 million dollars with completion expected in 2029. A public consultation will run through March 2027.',
  },
];

const current = () => state.items.find((a) => a.id === state.curId) || state.items[0] || null;
const sourceLink = (value) => {
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) ? escapeHTML(url.href) : '';
  } catch {
    return '';
  }
};
const chip = (label) => `<span class="chip ${escapeHTML(label)}">${escapeHTML(label)}</span>`;
const bar = (label, value, maximum, color) => `<div class="row"><span title="${escapeHTML(label)}">${escapeHTML(label)}</span><div class="bar"><i style="width:${maximum ? Math.max(0, (value / maximum) * 100) : 0}%;${color ? `background:${color};` : ''}"></i></div><b>${escapeHTML(value)}</b></div>`;
const emptyHtml = '<div class="card">No article analysed yet. <a href="#analyze">Analyse one</a> or <a href="#" class="sd">load the 3 fictional samples</a>.</div>';
const perspectiveNote = '<div class="note">Tone labels and Trust Scores are automated heuristics—not measures of factual accuracy, political bias, or publisher reliability. Inspect the clickable sentences and original article.</div>';

async function apiFetch(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (options.method && options.method !== 'GET') {
    headers['X-CSRF-Token'] = csrfToken;
  }
  const resp = await fetch(url, { ...options, headers });
  if (resp.headers.get('content-type')?.includes('application/pdf')) {
    if (!resp.ok) throw new Error('Could not generate PDF report.');
    return resp;
  }
  const payload = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(payload.error || 'The request could not be completed.');
  return payload;
}

async function refreshFromServer() {
  try {
    const data = await apiFetch('/api/history');
    state.items = Array.isArray(data.articles) ? data.articles : [];
    state.cmp = Array.isArray(data.comparisons) ? data.comparisons : [];
    state.dashboard = data.dashboard || {};
    state.comparisonStatuses = data.comparison_statuses || {};
    if (!state.items.some((a) => a.id === state.curId)) {
      state.curId = state.items[0]?.id ?? null;
    }
  } catch {
    state.items = [];
    state.cmp = [];
    state.dashboard = {};
    state.comparisonStatuses = {};
  }
}

function entityList(article) {
  const ent = article.entities || {};
  const groups = [
    ['People', ent.people || []],
    ['Organizations', ent.organizations || []],
    ['Locations', ent.locations || []],
  ];
  const msg = ent.message ? `<p class="mut">${escapeHTML(ent.message)}</p>` : '';
  return msg + groups.map(([cat, list]) => `<p><b>${escapeHTML(cat)}:</b> ${list.length ? list.map(escapeHTML).join(', ') : 'none found'}</p>`).join('');
}

function publisherPanel(article) {
  const url = sourceLink(article.source_url);
  if (!url) {
    return '<div class="card trust-panel"><h3>Publisher reliability</h3><p><b>Insufficient evidence</b></p><p class="mut">Add an original article URL to identify its publisher host and search for dated evidence.</p></div>';
  }
  const research = state.researchById[article.id];
  if (!research) {
    return `<div class="card trust-panel"><h3>Publisher reliability</h3><p><b>Insufficient evidence</b> · publisher host: ${escapeHTML(article.source_name)}</p><p class="mut">Search for ownership, editorial standards, corrections policies and independent assessments.</p><button data-trust="${escapeHTML(article.id)}" type="button">Search publisher evidence</button></div>`;
  }
  const refs = (research.evidence || []).map((item) => {
    const link = sourceLink(item.url);
    return `<li><b>${escapeHTML(item.category)}</b> · ${escapeHTML(item.publisher)}: ${link ? `<a href="${link}" target="_blank" rel="noopener noreferrer">${escapeHTML(item.title)}</a>` : escapeHTML(item.title)}<p class="mut">${escapeHTML(item.description || 'No description provided.')}</p><small class="mut">Retrieved ${escapeHTML(new Date(item.retrievedAt).toLocaleString())}</small></li>`;
  }).join('') || '<li>No source references were returned.</li>';
  return `<div class="card trust-panel"><h3>Publisher reliability</h3><p><b>${escapeHTML(research.rating || 'Insufficient evidence')}</b> · host: ${escapeHTML(research.domain || article.source_name)}</p><p>${escapeHTML(research.coverage || '')}</p>${research.setupMessage ? `<p class="mut">${escapeHTML(research.setupMessage)}</p>` : ''}<p class="mut">${escapeHTML(research.method || '')}</p><ul class="evidence-list">${refs}</ul><button data-trust="${escapeHTML(article.id)}" type="button">Refresh publisher search</button></div>`;
}

function showResult(article) {
  const original = sourceLink(article.source_url);
  const kws = (article.keywords || []).map((k) => `<span class="chip">${escapeHTML(k.word)} (${escapeHTML(k.count)})</span>`).join('');
  const ta = article.trust_assessment || (article.tone_evidence || {}).trust_assessment || null;
  const sufficient = ta ? Boolean(ta.sufficient) : true;
  const trustVal = ta ? (ta.display_score ?? 0) : Number(article.trust_score ?? 0);
  const trustHeading = ta ? escapeHTML(ta.status_label) : `${escapeHTML(trustVal)} / 100`;
  const coverageText = ta ? escapeHTML(ta.coverage_label) : '';
  const signalsHtml = ta && Array.isArray(ta.signals)
    ? ta.signals.map((sig) => {
      const pts = sig.status === 'Unable to assess' ? 'Not scored' : `+${sig.points}/${sig.weight} pts`;
      const evLinks = (sig.evidence || []).map((e) => e.url
        ? `<li><a href="${escapeHTML(e.url)}" ${e.url.startsWith('http') ? 'target="_blank" rel="noopener noreferrer"' : ''}>${escapeHTML(e.label)} ↗</a></li>`
        : `<li>${escapeHTML(e.label)}</li>`).join('');
      return `<li><b>[${escapeHTML(sig.status)}]</b> ${escapeHTML(sig.title)} <small class="mut">(${escapeHTML(pts)})</small><br><small class="mut">${escapeHTML(sig.summary)}</small>${evLinks ? `<ul>${evLinks}</ul>` : ''}</li>`;
    }).join('')
    : (article.trust_details || []).map((d) => `<li>${escapeHTML(d)}</li>`).join('');
  const complexity = article.reading_complexity?.label ? `${article.reading_complexity.label} — ${article.reading_complexity.message || ''}` : 'Unavailable';
  const compStatus = state.comparisonStatuses[String(article.id)] || null;
  const compStatusHtml = compStatus?.compared
    ? `<div class="note"><b>Compared</b> in ${escapeHTML(compStatus.comparison_count)} saved comparison${compStatus.comparison_count === 1 ? '' : 's'} with ${escapeHTML(compStatus.other_source_count)} other source${compStatus.other_source_count === 1 ? '' : 's'}. ${(compStatus.comparisons || []).map((c) => `<a href="/comparison/${escapeHTML(c.id)}">${escapeHTML(c.title)} ↗</a>`).join(' · ')}</div>`
    : '<div class="note"><b>Not compared yet.</b> Compare this article with related stories below or select 2–5 saved sources in <a href="#compare">Compare sources</a>.</div>';
  $('#res').innerHTML = `<div class="g" style="margin-top:14px">
    <div class="card result-card">
      <h3>${escapeHTML(article.title)}</h3>
      <div class="r mut">${escapeHTML(article.source_name)} · ${escapeHTML(article.language)} · ${escapeHTML(article.reading_minutes)} min read ${chip(article.tone)}</div>
      ${compStatusHtml}
      ${original ? `<p><a href="${original}" target="_blank" rel="noopener noreferrer">Open original article ↗</a></p>` : ''}
      <h3>Summary <small class="mut">(${escapeHTML(article.summary_method || 'extractive')})</small></h3>
      <p>${escapeHTML(article.summary)}</p>
      <h3>Key points</h3>
      <ul>${(article.key_points || []).map((p) => `<li>${escapeHTML(p)}</li>`).join('') || '<li>None extracted.</li>'}</ul>
    </div>
    <div class="card">
      <h3>Trust Score (transparency estimate)</h3>
      <div class="big">${trustHeading}</div>
      ${coverageText ? `<div class="r"><span class="chip">${coverageText}</span></div>` : ''}
      ${sufficient ? `<div class="bar" style="margin:10px 0"><i style="width:${Math.max(0, Math.min(100, trustVal))}%;background:linear-gradient(90deg,#bc8d45,var(--acc))"></i></div>` : ''}
      <p class="mut">Does not prove whether the article is true or false, and never uses tone, sentiment, political stance, or source popularity.</p>
      <ul>${signalsHtml}</ul>
      <h3>Reading complexity</h3>
      <p class="mut">${escapeHTML(complexity)}</p>
    </div>
  </div>
  <div class="card result-card">
    <h3>Keywords</h3>
    <div class="r">${kws || '<span class="mut">None detected.</span>'}</div>
    <h3 style="margin-top:12px">People, organisations, locations</h3>
    ${entityList(article)}
    <div class="r">
      <a class="btn" href="#perspective">See perspective</a>
      <a class="btn" href="#advanced">Ask Q&amp;A</a>
      <a class="btn" href="/report/${escapeHTML(article.id)}.pdf">PDF Report</a>
      <button data-helpful="${escapeHTML(article.id)}" type="button">Helpful</button>
      <button class="cp" type="button">Copy summary</button>
    </div>
    ${perspectiveNote}
    <details><summary>Text used for analysis</summary><p>${escapeHTML(article.article_text)}</p></details>
  </div>
  ${publisherPanel(article)}
  <div class="card" id="studio-related" style="margin-top:16px"><h3>Related stories</h3><p class="mut">Loading related coverage…</p></div>`;

  apiFetch(`/api/related/${article.id}`).then((data) => {
    const box = $('#studio-related');
    if (!box) return;
    const stories = Array.isArray(data.stories) ? data.stories : [];
    if (!stories.length) {
      box.innerHTML = '<h3>Related stories</h3><p class="mut">No live Google News RSS matches returned right now.</p>';
      return;
    }
    box.innerHTML = `<h3>Related stories</h3><p class="mut">Click Analyze &amp; Compare to extract (if permitted) and compare with this article.</p>${stories.map((s) => `<div class="it"><span><a href="${sourceLink(s.url) || '#'}" target="_blank" rel="noopener noreferrer"><b>${escapeHTML(s.title)}</b></a><br><small class="mut">${escapeHTML(s.source)} · ${escapeHTML(s.date || '')}</small></span><button data-rel-url="${escapeHTML(s.url)}" data-rel-title="${escapeHTML(s.title)}" data-rel-src="${escapeHTML(s.source)}" data-rel-base="${escapeHTML(article.id)}" type="button">Analyze &amp; Compare</button></div>`).join('')}<div id="studio-rel-status"></div>`;
  }).catch(() => {
    const box = $('#studio-related');
    if (box) box.innerHTML = '<h3>Related stories</h3><p class="mut">Unable to load live related stories right now.</p>';
  });
}

async function analyzeInput(text, title = '', source = '', url = '') {
  const output = $('#res');
  if (String(text || '').trim().length < 80 && !String(url || '').trim()) {
    output.innerHTML = '<div class="note" role="alert">Paste at least 80 characters, or enter a supported article URL.</div>';
    return;
  }
  output.innerHTML = '<div class="note" role="status">Analyzing article with unified NLP/AI backend...</div>';
  try {
    const payload = await apiFetch('/api/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text, title, source, url }),
    });
    state.curId = payload.article.id;
    await refreshFromServer();
    location.hash = '#analyze';
    route();
  } catch (error) {
    output.innerHTML = `<div class="note" role="alert">${escapeHTML(error.message)}</div>`;
  }
}

const R = {
  home() {
    const articles = state.items;
    const dash = state.dashboard || {};
    $('#stats').innerHTML = `
      <div class="card"><div class="big">${dash.total ?? articles.length}</div>Articles analyzed</div>
      <div class="card"><div class="big">${dash.compared ?? 0}</div>Articles in comparisons</div>
      <div class="card"><div class="big">${dash.saved_comparisons ?? state.cmp.length}</div>Saved comparisons</div>
      <div class="card"><div class="big">${dash.coverage_diversity?.distinct_sources ?? 0}</div>Sources recorded</div>`;
    $('#recent').innerHTML = articles.slice(0, 5).map((item) => `<div class="it"><span>${escapeHTML(item.title)}<br><small class="mut">${escapeHTML(item.source_name)}</small></span>${chip(item.tone)}</div>`).join('') || '<p class="mut">Nothing yet.</p>';
    const topics = dash.topics || [];
    $('#trend').innerHTML = topics.map((t) => `<span class="chip" style="margin:2px">${escapeHTML(t.topic)} (${escapeHTML(t.count)})</span>`).join('') || '<p class="mut">Topics appear after your first analysis.</p>';
    $('#qn').innerHTML = [...document.querySelectorAll('#section-links a[href^="#"]')].slice(1).map((link) => `<a class="btn" href="${link.hash}">${escapeHTML(link.textContent)}</a>`).join('');
  },
  analyze() {
    const article = current();
    if (article) showResult(article);
  },
  perspective() {
    const article = current();
    if (!article) { $('#pv').innerHTML = emptyHtml; return; }
    const ev = article.tone_evidence || {};
    const labels = ev.sentence_labels || [];
    const counts = { Supportive: 0, Critical: 0, Neutral: 0 };
    labels.forEach((l) => { counts[l] = (counts[l] || 0) + 1; });
    const sig = ev.signal_words || {};
    const strength = article.tone_confidence != null
      ? `${Math.round(Number(article.tone_confidence) * 100)}% model confidence`
      : `${Math.round((Number(article.tone_strength) || 0) * 100)}% signal strength (${article.tone_method || 'textblob'})`;
    const highlights = article.highlights || [];
    $('#pv').innerHTML = `<div class="card">
      <h3>${escapeHTML(article.title)}</h3>
      <div class="r">${chip(article.tone)} <b>${escapeHTML(strength)}</b></div>
      ${['Supportive', 'Neutral', 'Critical'].map((l) => bar(l, counts[l], labels.length || 1, `var(--${l === 'Supportive' ? 'sup' : l === 'Critical' ? 'cri' : 'neu'})`)).join('')}
      <p class="mut">${escapeHTML(ev.explanation || '')}</p>
      <p><b>Supportive cues:</b> ${(sig.supportive || []).map(escapeHTML).join(', ') || 'none'}<br>
      <b>Critical cues:</b> ${(sig.critical || []).map(escapeHTML).join(', ') || 'none'}<br>
      <b>Emotional cues:</b> ${(sig.emotional || []).map(escapeHTML).join(', ') || 'none'}</p>
      <h3>Clickable sentence inspector</h3>
      <p class="mut">Click any sentence below to inspect why it was highlighted in context.</p>
      <div class="hl-wrap">
        <div class="hl-box">${highlights.length ? highlights.map((h) => `<button type="button" class="hl-btn ${escapeHTML((h.tags || []).join(' '))}" data-hl-idx="${escapeHTML(h.index)}" data-hl-id="${escapeHTML(article.id)}">${escapeHTML(h.text)}</button>`).join(' ') : escapeHTML(article.article_text)}</div>
        <div class="hl-inspector" id="studio-hl-inspector"><p class="mut">Select a highlighted sentence to load a grounded explanation.</p></div>
      </div>
      ${perspectiveNote}
    </div>`;
  },
  compare() {
    $('#cl').innerHTML = state.items.map((a) => `<label class="it"><span><input type="checkbox" value="${escapeHTML(a.id)}"> ${escapeHTML(a.title)} <small class="mut">${escapeHTML(a.source_name)}</small></span>${chip(a.tone)}</label>`).join('') || emptyHtml;
    if (state.lastComparison) renderComparison(state.lastComparison);
  },
  advanced() {
    const article = current();
    if (!article) { $('#av').innerHTML = emptyHtml; return; }
    const tl = article.timeline || [];
    const claims = article.claims || [];
    $('#av').innerHTML = `<div class="g">
      <div class="card"><h3>Claim-like statements</h3><ul>${claims.map((c) => `<li>${escapeHTML(c)}</li>`).join('') || '<li>None matched</li>'}</ul><p class="mut">Selected by reporting/attribution cues; verify against primary sources.</p></div>
      <div class="card"><h3>Event timeline</h3>${tl.map((item) => `<p><b>${escapeHTML(item.date_text)}</b> — ${escapeHTML(item.evidence)}</p>`).join('') || '<p class="mut">No explicit dates found.</p>'}</div>
    </div>
    <div class="card">
      <h3>Ask a grounded question about this article</h3>
      <p class="mut">Answers cite verbatim passages from the analyzed text—or explain when the text lacks the answer.</p>
      <div class="r">
        <input id="studio-qa-input" placeholder="e.g., What costs, timelines, or officials are mentioned?" style="flex:1;min-width:220px">
        <button class="p" id="studio-qa-btn" data-qa-id="${escapeHTML(article.id)}" type="button">Ask</button>
      </div>
      <div id="studio-qa-out" aria-live="polite"></div>
    </div>`;
  },
  media() {
    const articles = state.items;
    if (!articles.length) { $('#md').innerHTML = emptyHtml; return; }
    const dash = state.dashboard || {};
    const tones = dash.tones || {};
    const sources = dash.sources || {};
    const keywords = dash.keywords || {};
    const entityPairs = dash.entity_mentions || [];
    const heatmap = dash.recent_similarity || [];
    const maxTone = Math.max(1, ...Object.values(tones));
    const maxSrc = Math.max(1, ...Object.values(sources));
    const maxKw = Math.max(1, ...Object.values(keywords));
    $('#md').innerHTML = `<div class="g">
      <div class="card"><h3>Tone distribution (${articles.length} saved)</h3>${Object.entries(tones).map(([l, c]) => bar(l, c, maxTone, `var(--${l === 'Supportive' ? 'sup' : l === 'Critical' ? 'cri' : 'neu'})`)).join('') || '<p class="mut">No data</p>'}</div>
      <div class="card"><h3>Top source domains</h3>${Object.entries(sources).map(([s, c]) => bar(s, c, maxSrc)).join('') || '<p class="mut">No URL-backed sources yet.</p>'}</div>
      <div class="card"><h3>Keyword frequency</h3>${Object.entries(keywords).map(([w, c]) => bar(w, c, maxKw)).join('') || '<p class="mut">No keywords yet.</p>'}</div>
    </div>
    <div class="g">
      <div class="card"><h3>Recent TF-IDF similarity (%)</h3>${heatmap.length >= 2 ? `<div class="sc"><div class="hm" style="grid-template-columns:repeat(${heatmap.length},minmax(44px,1fr))">${heatmap.map((row) => row.values.map((v) => `<div style="background:color-mix(in srgb,var(--acc) ${v}%,var(--card))" title="${escapeHTML(row.title)}">${v}%</div>`).join('')).join('')}</div></div>` : '<p class="mut">Analyze at least 2 articles for a similarity matrix.</p>'}<small class="mut">TF-IDF lexical similarity; not factual agreement.</small></div>
      <div class="card"><h3>Coverage diversity</h3><p>${escapeHTML(dash.coverage_diversity?.distinct_sources ?? 0)} distinct URL source(s); ${escapeHTML(dash.coverage_diversity?.pasted_only ?? 0)} pasted text article(s); top source share ${escapeHTML(dash.coverage_diversity?.top_source_share_pct ?? 0)}%.</p></div>
      <div class="card"><h3>Entity co-mentions</h3>${entityPairs.map((p) => `<p>${escapeHTML(p.pair)} <b>${escapeHTML(p.count)}</b></p>`).join('') || '<p class="mut">Available when spaCy or an AI provider extracts entities.</p>'}</div>
    </div>`;
  },
  history() {
    const query = ($('#hq').value || '').toLowerCase();
    const filter = $('#hf').value;
    const filtered = state.items.filter((a) => (!query || `${a.title}${a.source_name}${a.summary}`.toLowerCase().includes(query)) && (!filter || (filter === 'fav' ? a.favorite : a.tone === filter)));
    $('#hl').innerHTML = filtered.map((a) => `<div class="it"><span>${escapeHTML(a.title)}<br><small class="mut">${escapeHTML(a.source_name)} · ${escapeHTML(String(a.created_at || '').slice(0, 10))} · Trust ${escapeHTML(a.trust_score)}/100</small></span><span class="r">${chip(a.tone)}<button data-open="${escapeHTML(a.id)}" type="button">Open</button><button data-fav="${escapeHTML(a.id)}" type="button" aria-label="Favourite">${a.favorite ? '★' : '☆'}</button><button data-delete="${escapeHTML(a.id)}" type="button">Delete</button></span></div>`).join('') || '<p class="mut">No matching articles.</p>';
    $('#sc').innerHTML = state.cmp.map((c) => `<div class="it"><span><a href="/comparison/${escapeHTML(c.id)}">${escapeHTML(c.title)}</a><br><small class="mut">${escapeHTML(String(c.created_at || '').slice(0, 10))}</small></span></div>`).join('') || '<p class="mut">Run a comparison and it appears here.</p>';
  },
  feedback() {
    $('#fa').innerHTML = state.items.map((a) => `<option value="${escapeHTML(a.id)}">${escapeHTML(a.title)}</option>`).join('') || '<option value="">No articles</option>';
  },
  about() {},
};

function renderComparison(report, compId = state.lastComparisonId) {
  state.lastComparison = report;
  state.lastComparisonId = compId || null;
  const articles = report.articles || [];
  const matrix = report.matrix || [];
  const review = report.review_items || [];
  const savedLink = compId ? `<p><a class="btn" href="/comparison/${escapeHTML(compId)}">Open saved comparison #${escapeHTML(compId)} ↗</a></p>` : '';
  $('#cr').innerHTML = `<div class="card" style="margin-top:14px"><h3>Comparison summary</h3><p>${escapeHTML(report.written_explanation)}</p><p class="mut">${escapeHTML(report.method_note)} ${escapeHTML(report.discrepancy_note || '')}</p>${savedLink}</div>
    <div class="g">${articles.map((a) => `<div class="card"><h3><a href="/article/${escapeHTML(a.id)}">${escapeHTML(a.source)} — ${escapeHTML(a.title)}</a></h3>${chip(a.tone)} <small class="mut">Trust ${escapeHTML(a.trust_score)}/100</small><p style="margin-top:8px">${escapeHTML(a.summary)}</p></div>`).join('')}</div>
    <div class="card sc"><h3>TF-IDF similarity matrix (%)</h3><table><tr><th>Article</th>${articles.map((a) => `<th>${escapeHTML(a.source)}</th>`).join('')}</tr>${matrix.map((row) => `<tr><td><a href="/article/${escapeHTML(row.id)}">${escapeHTML(row.title)}</a></td>${row.values.map((v) => `<td>${escapeHTML(v)}%</td>`).join('')}</tr>`).join('')}</table></div>
    <div class="card"><h3>Numerical discrepancy alerts (review manually)</h3>${review.length ? review.map((r) => `<p><a href="/article/${escapeHTML(r.left_id)}"><b>${escapeHTML(r.left_title)}</b></a>: ${escapeHTML(r.left_excerpt)}<br><a href="/article/${escapeHTML(r.right_id)}"><b>${escapeHTML(r.right_title)}</b></a>: ${escapeHTML(r.right_excerpt)}</p>`).join('<hr style="border:0;border-top:1px solid var(--line)">') : '<p class="mut">No numerical discrepancy pairs matched.</p>'}</div>`;
}

function closeSectionNav() {
  $('#nav').classList.remove('menu-open');
  $('#nav-toggle').setAttribute('aria-expanded', 'false');
}

function route() {
  closeSectionNav();
  const requested = (location.hash || '#home').slice(1);
  const section = R[requested] ? requested : 'home';
  document.querySelectorAll('section').forEach((item) => item.classList.toggle('on', item.id === `v-${section}`));
  document.querySelectorAll('#section-links a[href^="#"]').forEach((link) => link.classList.toggle('on', link.hash === `#${section}`));
  R[section]();
  scrollTo(0, 0);
}

$('#nav-toggle').addEventListener('click', () => {
  const open = $('#nav').classList.toggle('menu-open');
  $('#nav-toggle').setAttribute('aria-expanded', String(open));
});
$('#section-links').addEventListener('click', (event) => {
  if (event.target.closest('a')) closeSectionNav();
});
document.addEventListener('keydown', (event) => {
  if (event.key === 'Escape') closeSectionNav();
});

async function seedSamples() {
  const button = $('#seed');
  if (button) button.disabled = true;
  try {
    await apiFetch('/demo-seed', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    await refreshFromServer();
    location.hash = '#compare';
    route();
  } catch (error) {
    $('#recent').innerHTML = `<div class="note" role="alert">${escapeHTML(error.message)}</div>`;
  } finally {
    if (button) button.disabled = false;
  }
}

document.addEventListener('click', async (event) => {
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;
  const button = target.closest('button');
  if (target.closest('.sd')) { event.preventDefault(); await seedSamples(); return; }
  if (button?.id === 'seed') { await seedSamples(); return; }
  if (button?.id === 'sm') {
    const s = SAMPLES[0];
    $('#txt').value = s.text;
    $('#ttl').value = s.title;
    $('#src').value = s.src;
    return;
  }
  if (button?.id === 'qgo') { await analyzeInput($('#quick').value); return; }
  if (button?.id === 'go') { await analyzeInput($('#txt').value, $('#ttl').value, $('#src').value, $('#url').value); return; }
  if (button?.id === 'theme') {
    const root = document.documentElement;
    root.dataset.theme = (root.dataset.theme || 'dark') === 'dark' ? 'light' : 'dark';
    try { localStorage.setItem('newslens-theme', root.dataset.theme); } catch { /* ignore */ }
    return;
  }
  if (target.closest('.cp')) {
    const a = current();
    if (a) navigator.clipboard?.writeText(a.summary || '').then(() => { target.closest('.cp').textContent = 'Copied'; });
    return;
  }
  if (button?.dataset.helpful) {
    try {
      await apiFetch('/api/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ analysis_id: Number(button.dataset.helpful), kind: 'helpful', note: '' }),
      });
      button.textContent = 'Thanks';
      button.disabled = true;
    } catch { /* ignore */ }
    return;
  }
  if (button?.dataset.trust) {
    const id = Number(button.dataset.trust);
    const article = state.items.find((a) => a.id === id);
    if (!article) return;
    button.disabled = true;
    button.textContent = 'Searching references...';
    try {
      const payload = await apiFetch('/api/publisher-research', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: article.source_url }),
      });
      state.researchById[id] = payload.research;
      showResult(article);
    } catch (err) {
      button.disabled = false;
      button.textContent = 'Retry publisher search';
    }
    return;
  }
  if (button?.dataset.relUrl) {
    const out = $('#studio-rel-status');
    const relPayload = {
      base_id: Number(button.dataset.relBase),
      url: button.dataset.relUrl,
      title: button.dataset.relTitle || '',
      source_name: button.dataset.relSrc || '',
    };
    button.disabled = true;
    button.textContent = 'Extracting & comparing...';
    try {
      const resp = await fetch('/api/compare-related', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
        body: JSON.stringify(relPayload),
      });
      const data = await resp.json().catch(() => ({}));
      if (resp.ok && data.ok) {
        await refreshFromServer();
        if (out) out.innerHTML = `<div class="note">Saved analysis #${escapeHTML(data.article_id)} and comparison #${escapeHTML(data.comparison_id)}. <a href="${escapeHTML(data.comparison_url)}">View saved comparison →</a></div>`;
        button.textContent = 'Compared ✓';
      } else {
        button.disabled = false;
        button.textContent = 'Analyze & Compare';
        if (out) {
          out.innerHTML = `<div class="note">${escapeHTML(data.error || 'Could not extract article automatically.')}<br><textarea id="studio-rel-paste" placeholder="Fallback: paste at least 80 characters of the related article here..." style="min-height:90px;margin-top:8px"></textarea><button id="studio-rel-paste-go" class="p" type="button" style="margin-top:8px">Analyze pasted text &amp; compare</button></div>`;
          $('#studio-rel-paste-go')?.addEventListener('click', async () => {
            const pasted = ($('#studio-rel-paste')?.value || '').trim();
            if (pasted.length < 80) return;
            const r2 = await fetch('/api/compare-related', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
              body: JSON.stringify({ ...relPayload, text: pasted }),
            });
            const d2 = await r2.json().catch(() => ({}));
            if (r2.ok && d2.ok) {
              await refreshFromServer();
              out.innerHTML = `<div class="note">Saved analysis #${escapeHTML(d2.article_id)} and comparison #${escapeHTML(d2.comparison_id)}. <a href="${escapeHTML(d2.comparison_url)}">View saved comparison →</a></div>`;
            }
          });
        }
      }
    } catch {
      button.disabled = false;
      button.textContent = 'Analyze & Compare';
    }
    return;
  }
  if (button?.dataset.hlIdx != null) {
    const box = $('#studio-hl-inspector');
    document.querySelectorAll('.hl-btn').forEach((b) => b.classList.remove('active-hl'));
    button.classList.add('active-hl');
    box.innerHTML = '<p class="mut">Loading grounded explanation...</p>';
    try {
      const data = await apiFetch('/api/explain-sentence', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          analysis_id: Number(button.dataset.hlId),
          sentence_index: Number(button.dataset.hlIdx),
        }),
      });
      box.innerHTML = `<p><b>${escapeHTML(data.sentence)}</b></p><p>${escapeHTML(data.explanation)}</p><small class="mut">${escapeHTML(data.method)} · ${escapeHTML(data.caveat)}</small>`;
    } catch (err) {
      box.innerHTML = `<p class="mut">${escapeHTML(err.message)}</p>`;
    }
    return;
  }
  if (button?.id === 'studio-qa-btn') {
    const question = ($('#studio-qa-input')?.value || '').trim();
    const out = $('#studio-qa-out');
    if (!question) return;
    out.innerHTML = '<p class="mut">Searching analyzed passages...</p>';
    try {
      const data = await apiFetch('/api/qa', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ analysis_id: Number(button.dataset.qaId), question }),
      });
      const cites = (data.citations || []).map((c) => `<div class="qa-cite"><b>${escapeHTML(c.title)}</b><div>${escapeHTML(c.passage)}</div></div>`).join('');
      out.innerHTML = `<p style="margin-top:10px">${escapeHTML(data.answer)}</p>${cites}<small class="mut">${escapeHTML(data.method)}</small>`;
    } catch (err) {
      out.innerHTML = `<p class="mut">${escapeHTML(err.message)}</p>`;
    }
    return;
  }
  if (button?.dataset.open) {
    state.curId = Number(button.dataset.open);
    location.hash = '#analyze';
    return;
  }
  if (button?.dataset.fav) {
    await apiFetch(`/api/favorite/${Number(button.dataset.fav)}`, { method: 'POST' });
    await refreshFromServer();
    R.history();
    return;
  }
  if (button?.dataset.delete) {
    await apiFetch(`/api/article/${Number(button.dataset.delete)}`, { method: 'DELETE' });
    await refreshFromServer();
    R.history();
    return;
  }
  if (button?.id === 'cd') {
    if (button.dataset.armed === 'true') {
      await apiFetch('/api/delete-all', { method: 'POST' });
      await refreshFromServer();
      button.dataset.armed = 'false';
      button.textContent = 'Delete all';
      R.history();
    } else {
      button.dataset.armed = 'true';
      button.textContent = 'Click again to confirm';
      setTimeout(() => {
        if (button.dataset.armed === 'true') { button.dataset.armed = 'false'; button.textContent = 'Delete all'; }
      }, 4000);
    }
    return;
  }
  if (button?.id === 'ej') { window.location.href = '/export.json'; return; }
  if (button?.id === 'ec') { window.location.href = '/export.csv'; return; }
  if (button?.id === 'rp') {
    button.disabled = true;
    try {
      const resp = await apiFetch('/api/report', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      const blob = await resp.blob();
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = 'newslens-portfolio-report.pdf';
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 500);
    } finally {
      button.disabled = false;
    }
    return;
  }
  if (button?.id === 'cg') {
    const ids = [...document.querySelectorAll('#cl input:checked')].map((i) => Number(i.value));
    if (ids.length < 2 || ids.length > 5) {
      $('#cr').innerHTML = '<div class="note">Select between 2 and 5 articles.</div>';
      return;
    }
    $('#cr').innerHTML = '<div class="note">Running TF-IDF &amp; AI comparison...</div>';
    try {
      const payload = await apiFetch('/api/compare', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids }),
      });
      await refreshFromServer();
      renderComparison(payload.comparison, payload.id);
    } catch (err) {
      $('#cr').innerHTML = `<div class="note">${escapeHTML(err.message)}</div>`;
    }
    return;
  }
  if (button?.id === 'fs') {
    const aid = Number($('#fa').value);
    const kind = $('#fk').value;
    const note = $('#fm').value.trim();
    if (!aid) return;
    try {
      await apiFetch('/api/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ analysis_id: aid, kind, note }),
      });
      $('#fm').value = '';
      $('#fb-status').innerHTML = '<p class="mut">Feedback saved.</p>';
    } catch (err) {
      $('#fb-status').innerHTML = `<p class="mut">${escapeHTML(err.message)}</p>`;
    }
  }
});

$('#hq')?.addEventListener('input', () => R.history());
$('#hf')?.addEventListener('input', () => R.history());

(function initializeHero() {
  const hero = $('#hero');
  if (!hero) return;
  let markup = '';
  for (let i = 0; i < 4; i += 1) {
    markup += '<g class="sh"><polygon points="40,70 140,25 240,70 140,115"/><path d="M80,70l60-27M100,76l60-27M120,82l60-27" opacity=".6"/></g>';
  }
  hero.innerHTML = markup;
  const layers = [...hero.querySelectorAll('.sh')];
  layers.forEach((layer, index) => layer.setAttribute('transform', `translate(0,${index * 32})`));
  if (matchMedia('(prefers-reduced-motion:reduce)').matches) return;
  addEventListener('pointermove', (event) => layers.forEach((layer, index) => {
    const rect = layer.getBoundingClientRect();
    const distance = Math.hypot(event.clientX - (rect.left + rect.width / 2), event.clientY - (rect.top + rect.height / 2));
    const lift = Math.max(0, 34 - distance / 5);
    layer.style.transition = 'transform .2s';
    layer.setAttribute('transform', `translate(0,${index * 32 - lift})`);
  }));
})();

addEventListener('hashchange', route);
let savedTheme = null;
try { savedTheme = localStorage.getItem('newslens-theme'); } catch { /* ignore */ }
if (savedTheme === 'light' || savedTheme === 'dark') document.documentElement.dataset.theme = savedTheme;

refreshFromServer().then(route);
