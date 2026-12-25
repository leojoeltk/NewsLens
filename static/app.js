const csrfToken = document.querySelector('meta[name="csrf-token"]')?.getAttribute('content') || '';

// Auto-scroll to active analysis, fallback, or comparison section when loaded without a fragment hash
if (!window.location.hash) {
  const focusSection = document.getElementById('related-fallback-card')
    || document.getElementById('results')
    || document.getElementById('saved-article')
    || document.getElementById('comparison');
  if (focusSection) {
    window.requestAnimationFrame(() => {
      focusSection.scrollIntoView({ behavior: 'auto', block: 'start' });
    });
  }
}

const tabs = [...document.querySelectorAll('.tab')];
const inputModeField = document.getElementById('input_mode');
tabs.forEach((tab) => tab.addEventListener('click', () => {
  tabs.forEach((item) => {
    const active = item === tab;
    item.classList.toggle('active', active);
    item.setAttribute('aria-selected', String(active));
  });
  document.querySelectorAll('.input-panel').forEach((panel) => {
    panel.classList.toggle('active-panel', panel.id === tab.dataset.target);
  });
  if (inputModeField && tab.dataset.mode) {
    inputModeField.value = tab.dataset.mode;
  }
}));

const articleInput = document.getElementById('article_text');
const counter = document.getElementById('char-count');
if (articleInput && counter) {
  const updateCount = () => {
    counter.textContent = `${articleInput.value.length.toLocaleString()} characters`;
  };
  articleInput.addEventListener('input', updateCount);
  updateCount();
}

const form = document.getElementById('analysis-form');
if (form) {
  form.addEventListener('submit', () => {
    const button = form.querySelector('.primary-button');
    if (button) {
      button.disabled = true;
      button.innerHTML = 'Analyzing article <span class="spinner" aria-hidden="true"></span>';
    }
  });
}

const comparisonForm = document.getElementById('compare-form');
const selectionStatus = document.getElementById('compare-selection-status');
const compareChecks = [...document.querySelectorAll('.compare-check')];
const updateSelectionCount = () => {
  if (!selectionStatus) return;
  const count = compareChecks.filter((box) => box.checked).length;
  selectionStatus.textContent = count === 0
    ? '0 selected — pick 2–5 articles to compare'
    : `${count} selected — ${count >= 2 && count <= 5 ? 'ready to compare' : 'select 2–5 articles'}`;
};
if (compareChecks.length) {
  compareChecks.forEach((box) => box.addEventListener('change', updateSelectionCount));
  updateSelectionCount();
}
if (comparisonForm) {
  comparisonForm.addEventListener('submit', (event) => {
    const count = document.querySelectorAll('.compare-check:checked').length;
    if (count < 2 || count > 5) {
      event.preventDefault();
      window.alert('Select between two and five articles to compare.');
    }
  });
}

document.querySelectorAll('[data-copy]').forEach((button) => button.addEventListener('click', async () => {
  const original = button.textContent;
  try {
    await navigator.clipboard.writeText(button.dataset.copy || '');
    button.textContent = 'Copied';
  } catch (_error) {
    const helper = document.createElement('textarea');
    helper.value = button.dataset.copy || '';
    helper.style.position = 'fixed';
    helper.style.opacity = '0';
    document.body.appendChild(helper);
    helper.select();
    try {
      document.execCommand('copy');
      button.textContent = 'Copied';
    } catch (_fallbackError) {
      button.textContent = 'Select text to copy';
    }
    helper.remove();
  }
  window.setTimeout(() => { button.textContent = original; }, 1800);
}));

const themeButton = document.getElementById('theme-toggle');
const setTheme = (theme) => {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('newslens-theme', theme); } catch (_error) { /* Storage disabled. */ }
  if (themeButton) themeButton.setAttribute('aria-pressed', String(theme === 'dark'));
};
let preferredTheme = 'light';
try { preferredTheme = localStorage.getItem('newslens-theme') || 'light'; } catch (_error) { /* Default light. */ }
setTheme(preferredTheme);
if (themeButton) {
  themeButton.addEventListener('click', () => {
    setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  });
}

// Interactive clickable smart-highlighted sentence inspector
const readerCard = document.querySelector('.smart-reader-card');
const inspector = document.getElementById('sentence-inspector');
if (readerCard && inspector) {
  const analysisId = Number(readerCard.dataset.analysisId);
  const sentenceButtons = [...readerCard.querySelectorAll('.hl-sentence')];

  const renderInspector = (data) => {
    inspector.replaceChildren();
    const eyebrow = document.createElement('div');
    eyebrow.className = 'eyebrow';
    eyebrow.textContent = 'SENTENCE EXPLANATION';
    inspector.appendChild(eyebrow);

    if (data.error) {
      const err = document.createElement('p');
      err.textContent = data.error;
      inspector.appendChild(err);
      return;
    }

    const title = document.createElement('h4');
    title.textContent = data.sentence || '';
    inspector.appendChild(title);

    if (Array.isArray(data.tags) && data.tags.length) {
      const chips = document.createElement('div');
      chips.className = 'chips';
      data.tags.forEach((tag) => {
        const span = document.createElement('span');
        span.textContent = tag;
        chips.appendChild(span);
      });
      inspector.appendChild(chips);
    }

    const exp = document.createElement('p');
    exp.textContent = data.explanation || '';
    inspector.appendChild(exp);

    const method = document.createElement('small');
    method.className = 'caveat-inline';
    method.textContent = `${data.method || ''} · ${data.caveat || ''}`;
    inspector.appendChild(method);
  };

  sentenceButtons.forEach((btn) => {
    btn.addEventListener('click', async () => {
      sentenceButtons.forEach((b) => b.classList.remove('active-hl'));
      btn.classList.add('active-hl');
      inspector.textContent = 'Loading grounded explanation...';
      try {
        const resp = await fetch('/api/explain-sentence', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRF-Token': csrfToken,
          },
          body: JSON.stringify({
            analysis_id: analysisId,
            sentence_index: Number(btn.dataset.sentenceIndex),
          }),
        });
        const data = await resp.json();
        renderInspector(data);
      } catch (_err) {
        renderInspector({ error: 'Unable to load sentence explanation right now.' });
      }
    });
  });
}

// Grounded Q&A for single article or comparison
document.querySelectorAll('.qa-card').forEach((card) => {
  const scope = card.dataset.qaScope;
  const targetId = Number(card.dataset.qaId);
  const qaForm = card.querySelector('.qa-form');
  const output = card.querySelector('.qa-output');
  if (!qaForm || !output) return;

  const renderQa = (data) => {
    output.replaceChildren();
    const box = document.createElement('div');
    box.className = 'qa-answer';

    if (data.error) {
      const err = document.createElement('p');
      err.textContent = data.error;
      box.appendChild(err);
      output.appendChild(box);
      return;
    }

    const ans = document.createElement('p');
    ans.textContent = data.answer || '';
    box.appendChild(ans);

    if (Array.isArray(data.citations) && data.citations.length) {
      const list = document.createElement('div');
      list.className = 'qa-citations';
      data.citations.forEach((cit) => {
        const item = document.createElement('div');
        item.className = 'qa-citation';
        const strong = document.createElement('strong');
        strong.textContent = cit.title || `Article #${cit.article_id || ''}`;
        const quote = document.createElement('blockquote');
        quote.textContent = cit.passage || '';
        item.appendChild(strong);
        item.appendChild(quote);
        list.appendChild(item);
      });
      box.appendChild(list);
    }

    const meta = document.createElement('small');
    meta.className = 'caveat-inline';
    meta.textContent = `Method: ${data.method || 'Grounded Q&A'}`;
    box.appendChild(meta);
    output.appendChild(box);
  };

  qaForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const input = qaForm.querySelector('input[name="question"]');
    const question = (input?.value || '').trim();
    if (!question) return;
    output.textContent = 'Searching analyzed passages...';
    const payload = { question };
    if (scope === 'article') payload.analysis_id = targetId;
    else payload.comparison_id = targetId;

    try {
      const resp = await fetch('/api/qa', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      renderQa(data);
    } catch (_err) {
      renderQa({ error: 'Unable to run Q&A right now.' });
    }
  });
});

// Dashboard Chart.js visualizations
const dataNode = document.getElementById('dashboard-data');
let dashboard = {};
if (dataNode) {
  try { dashboard = JSON.parse(dataNode.textContent); } catch (_error) { dashboard = {}; }
}

if (window.Chart && dataNode) {
  const palette = ['#477a59', '#8c74ac', '#c08c39', '#547c9d', '#a7655b', '#62a18a', '#747f91', '#c26c87'];
  const draw = (id, labels, values, type = 'bar', label = 'Saved analyses') => {
    const canvas = document.getElementById(id);
    if (!canvas || !labels.length) return;
    new Chart(canvas, {
      type,
      data: {
        labels,
        datasets: [{ label, data: values, backgroundColor: palette, borderRadius: 6, maxBarThickness: 36 }],
      },
      options: {
        responsive: true,
        plugins: { legend: { display: type === 'doughnut', position: 'bottom' } },
        scales: type === 'doughnut' ? {} : {
          x: { beginAtZero: true, grid: { color: 'rgba(120,135,125,.12)' } },
          y: { beginAtZero: true, ticks: { precision: 0 }, grid: { display: false } },
        },
      },
    });
    const fallback = canvas.parentElement.querySelector('.chart-fallback');
    if (fallback) fallback.hidden = true;
  };

  const tones = dashboard.tones || {};
  draw('tone-chart', Object.keys(tones), Object.values(tones), 'doughnut', 'Articles by tone estimate');
  const sources = dashboard.sources || {};
  draw('source-chart', Object.keys(sources), Object.values(sources), 'bar', 'Saved articles by source');
  const keywords = dashboard.keywords || {};
  draw('keyword-chart', Object.keys(keywords), Object.values(keywords), 'bar', 'Keyword occurrences');
  const topics = dashboard.topics || [];
  draw('topic-chart', topics.map((t) => t.topic), topics.map((t) => t.count), 'bar', 'Articles per topic cluster');
  const entityPairs = dashboard.entity_mentions || [];
  draw('entity-chart', entityPairs.map((item) => item.pair), entityPairs.map((item) => item.count), 'bar', 'Co-mentions');
}

// Publisher reliability & web evidence search
const researchBtn = document.getElementById('publisher-research-btn');
const researchOut = document.getElementById('publisher-research-output');
if (researchBtn && researchOut) {
  const renderResearch = (research) => {
    researchOut.replaceChildren();
    if (!research) return;
    if (research.error) {
      const err = document.createElement('p');
      err.textContent = research.error;
      researchOut.appendChild(err);
      return;
    }
    const meta = document.createElement('p');
    const ratingStrong = document.createElement('strong');
    ratingStrong.textContent = research.rating || 'Insufficient evidence';
    meta.appendChild(ratingStrong);
    meta.appendChild(document.createTextNode(` · ${research.coverage || ''}`));
    researchOut.appendChild(meta);

    if (research.setupMessage) {
      const msg = document.createElement('p');
      msg.className = 'caveat-inline';
      msg.textContent = research.setupMessage;
      researchOut.appendChild(msg);
    }

    if (Array.isArray(research.evidence) && research.evidence.length) {
      const list = document.createElement('ul');
      list.className = 'research-evidence-list';
      research.evidence.forEach((item) => {
        const li = document.createElement('li');
        const cat = document.createElement('strong');
        cat.textContent = `[${item.category || 'Reference'}] ${item.publisher || ''}: `;
        li.appendChild(cat);
        if (item.url) {
          const link = document.createElement('a');
          link.href = item.url;
          link.target = '_blank';
          link.rel = 'noopener noreferrer';
          link.textContent = item.title || item.url;
          li.appendChild(link);
        } else {
          li.appendChild(document.createTextNode(item.title || ''));
        }
        if (item.description) {
          const desc = document.createElement('p');
          desc.textContent = item.description;
          li.appendChild(desc);
        }
        list.appendChild(li);
      });
      researchOut.appendChild(list);
    }

    const method = document.createElement('small');
    method.className = 'caveat-inline';
    method.textContent = research.method || '';
    researchOut.appendChild(method);
  };

  const researchCard = document.querySelector('.publisher-research-card');
  const analysisIdForResearch = Number(document.querySelector('.smart-reader-card')?.dataset.analysisId || 0);
  researchBtn.addEventListener('click', async () => {
    const url = researchBtn.dataset.url || '';
    if (!url) return;
    researchBtn.disabled = true;
    researchBtn.textContent = 'Searching references...';
    researchOut.textContent = 'Querying configured web research provider...';
    try {
      const resp = await fetch('/api/publisher-research', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRF-Token': csrfToken,
        },
        body: JSON.stringify({ url, analysis_id: analysisIdForResearch || undefined }),
      });
      const data = await resp.json();
      renderResearch(resp.ok ? data.research : { error: data.error || 'Research request failed.' });
    } catch (_err) {
      renderResearch({ error: 'Unable to contact publisher research service.' });
    } finally {
      researchBtn.disabled = false;
      researchBtn.textContent = 'Refresh publisher evidence ↗';
    }
  });
}

// Progressive enhancement for "Analyze & Compare" on related-story cards
const refreshDashboardMetrics = async () => {
  try {
    const resp = await fetch('/api/dashboard');
    if (!resp.ok) return;
    const dash = await resp.json();
    const map = {
      total: dash.total,
      compared: dash.compared,
      saved_comparisons: dash.saved_comparisons,
      distinct_sources: dash.coverage_diversity?.distinct_sources,
    };
    Object.entries(map).forEach(([key, val]) => {
      const cardStrong = document.querySelector(`.metric-card[data-metric="${key}"] strong`);
      if (cardStrong && typeof val === 'number') cardStrong.textContent = String(val);
    });
  } catch { /* ignore */ }
};

const updateComparisonStatusBanner = (status) => {
  const banner = document.getElementById('article-comparison-status');
  if (!banner || !status) return;
  banner.classList.toggle('is-compared', Boolean(status.compared));
  banner.replaceChildren();
  const main = document.createElement('div');
  main.className = 'comparison-status-main';
  const pill = document.createElement('span');
  pill.className = 'pill status-badge';
  pill.textContent = status.compared ? 'Compared' : 'Not yet compared';
  main.appendChild(pill);
  const text = document.createElement('span');
  text.textContent = status.compared
    ? `Compared in ${status.comparison_count} saved comparison${status.comparison_count === 1 ? '' : 's'} with ${status.other_source_count} other source${status.other_source_count === 1 ? '' : 's'} (${status.other_article_count} other article${status.other_article_count === 1 ? '' : 's'}).`
    : 'Not compared yet.';
  main.appendChild(text);
  banner.appendChild(main);

  if (Array.isArray(status.comparisons) && status.comparisons.length) {
    const links = document.createElement('div');
    links.className = 'comparison-status-links';
    status.comparisons.forEach((c) => {
      const a = document.createElement('a');
      a.className = 'secondary-button';
      a.href = `/comparison/${c.id}`;
      a.textContent = `${String(c.title || 'Comparison').slice(0, 54)} ↗`;
      links.appendChild(a);
    });
    banner.appendChild(links);
  }
};

const bindRelatedCompareForm = (relForm) => {
  const feedbackBox = relForm.parentElement?.querySelector('.related-compare-feedback');
  const submitBtn = relForm.querySelector('.compare-related-button');

  const showSuccess = (data) => {
    if (!feedbackBox) return;
    feedbackBox.replaceChildren();
    const box = document.createElement('div');
    box.className = 'related-compare-result success';
    const msg = document.createElement('p');
    msg.textContent = `Saved analysis #${data.article_id} and comparison #${data.comparison_id}.`;
    box.appendChild(msg);
    const links = document.createElement('div');
    links.className = 'related-compare-links';
    const compLink = document.createElement('a');
    compLink.className = 'secondary-button';
    compLink.href = data.comparison_url;
    compLink.textContent = 'View saved comparison →';
    const artLink = document.createElement('a');
    artLink.className = 'secondary-button';
    artLink.href = data.article_url;
    artLink.textContent = 'View article report';
    links.appendChild(compLink);
    links.appendChild(artLink);
    box.appendChild(links);
    feedbackBox.appendChild(box);
  };

  const showFallback = (errMsg, payload) => {
    if (!feedbackBox) return;
    feedbackBox.replaceChildren();
    const box = document.createElement('div');
    box.className = 'related-compare-result error';
    const msg = document.createElement('p');
    msg.textContent = errMsg;
    box.appendChild(msg);

    const hint = document.createElement('p');
    hint.className = 'caveat-inline';
    hint.textContent = 'Fallback: open the original coverage link above in a new tab, copy the text, and paste it below to compare.';
    box.appendChild(hint);

    const fallbackForm = document.createElement('form');
    fallbackForm.className = 'inline-fallback-form';
    fallbackForm.action = '/compare-related';
    fallbackForm.method = 'post';

    const textarea = document.createElement('textarea');
    textarea.name = 'article_text';
    textarea.rows = 4;
    textarea.required = true;
    textarea.placeholder = 'Paste at least 80 characters of the related article text...';
    fallbackForm.appendChild(textarea);

    const sendBtn = document.createElement('button');
    sendBtn.type = 'submit';
    sendBtn.className = 'secondary-button';
    sendBtn.textContent = 'Analyze pasted text & compare →';
    fallbackForm.appendChild(sendBtn);

    fallbackForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const pasted = textarea.value.trim();
      if (pasted.length < 80) {
        hint.textContent = 'Paste at least 80 characters of article text.';
        return;
      }
      sendBtn.disabled = true;
      sendBtn.textContent = 'Comparing...';
      try {
        const resp = await fetch('/api/compare-related', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
          body: JSON.stringify({ ...payload, text: pasted }),
        });
        const data = await resp.json();
        if (!resp.ok || !data.ok) {
          hint.textContent = data.error || 'Could not compare pasted text.';
          sendBtn.disabled = false;
          sendBtn.textContent = 'Analyze pasted text & compare →';
          return;
        }
        showSuccess(data);
        updateComparisonStatusBanner(data.article_comparison_status);
        refreshDashboardMetrics();
      } catch {
        hint.textContent = 'Network error while comparing pasted text.';
        sendBtn.disabled = false;
        sendBtn.textContent = 'Analyze pasted text & compare →';
      }
    });

    box.appendChild(fallbackForm);
    feedbackBox.appendChild(box);
  };

  relForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = 'Extracting & comparing...';
    }
    const fd = new FormData(relForm);
    const payload = {
      base_id: Number(fd.get('base_id')),
      url: String(fd.get('url') || ''),
      title: String(fd.get('title') || ''),
      source_name: String(fd.get('source_name') || ''),
    };
    try {
      const resp = await fetch('/api/compare-related', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (resp.ok && data.ok) {
        showSuccess(data);
        updateComparisonStatusBanner(data.article_comparison_status);
        refreshDashboardMetrics();
      } else if (data.fallback_available) {
        showFallback(data.error || 'Automatic extraction failed.', payload);
      } else if (feedbackBox) {
        feedbackBox.textContent = data.error || 'Could not compare this related story.';
      }
    } catch {
      showFallback('Could not extract that article automatically. Paste its text below to compare.', payload);
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.innerHTML = 'Analyze &amp; Compare <span>→</span>';
      }
    }
  });
};

document.querySelectorAll('.related-compare-form').forEach(bindRelatedCompareForm);

// Auto-load live related stories when viewing a saved article (/article/<id>)
const liveRelatedContainer = document.getElementById('live-related-grid');
if (liveRelatedContainer) {
  const baseId = Number(liveRelatedContainer.dataset.relatedArticleId);
  const isAdult = liveRelatedContainer.dataset.adult === '1';
  if (baseId) {
    fetch(`/api/related/${baseId}`)
      .then((resp) => resp.json().then((data) => ({ ok: resp.ok, data })))
      .then(({ ok, data }) => {
        liveRelatedContainer.replaceChildren();
        const stories = ok && Array.isArray(data.stories) ? data.stories : [];
        if (!stories.length) {
          const empty = document.createElement('div');
          empty.className = 'empty-state';
          empty.textContent = 'No matching live headlines were returned from Google News RSS right now. Try searching a topic in Discover or compare with saved articles in History.';
          liveRelatedContainer.appendChild(empty);
          return;
        }
        const grid = document.createElement('div');
        grid.className = 'news-grid';
        stories.forEach((story) => {
          const wrap = document.createElement('div');
          wrap.className = 'news-result';

          const card = document.createElement('a');
          card.className = 'news-card';
          card.href = story.url || '#';
          card.target = '_blank';
          card.rel = 'noopener noreferrer';

          const imgWrap = document.createElement('div');
          if (story.image_url && isAdult) {
            imgWrap.className = 'news-image';
            const img = document.createElement('img');
            img.src = story.image_url;
            img.alt = `Thumbnail for ${story.title || ''}`;
            img.loading = 'lazy';
            img.referrerPolicy = 'no-referrer';
            imgWrap.appendChild(img);
            const arrow = document.createElement('b');
            arrow.setAttribute('aria-hidden', 'true');
            arrow.textContent = '↗';
            imgWrap.appendChild(arrow);
          } else {
            imgWrap.className = 'news-image placeholder-image';
            const span = document.createElement('span');
            span.textContent = 'NEWSLENS';
            const arrow = document.createElement('b');
            arrow.setAttribute('aria-hidden', 'true');
            arrow.textContent = '↗';
            imgWrap.appendChild(span);
            imgWrap.appendChild(arrow);
          }
          card.appendChild(imgWrap);

          const copy = document.createElement('div');
          copy.className = 'news-copy';
          const srcDiv = document.createElement('div');
          srcDiv.className = 'news-source';
          srcDiv.textContent = `${story.source || 'News source'} · ${story.date || 'Date unavailable'}`;
          const h3 = document.createElement('h3');
          h3.textContent = story.title || 'Related article';
          const p = document.createElement('p');
          p.textContent = story.description || '';
          const linkSpan = document.createElement('span');
          linkSpan.className = 'source-link';
          linkSpan.textContent = 'Open original coverage ↗';
          copy.appendChild(srcDiv);
          copy.appendChild(h3);
          copy.appendChild(p);
          copy.appendChild(linkSpan);
          card.appendChild(copy);
          wrap.appendChild(card);

          const form = document.createElement('form');
          form.className = 'related-compare-form';
          form.action = '/compare-related';
          form.method = 'post';
          const addHidden = (name, value) => {
            const inp = document.createElement('input');
            inp.type = 'hidden';
            inp.name = name;
            inp.value = String(value ?? '');
            form.appendChild(inp);
          };
          addHidden('csrf_token', csrfToken);
          addHidden('base_id', baseId);
          addHidden('url', story.url || '');
          addHidden('title', story.title || '');
          addHidden('source_name', story.source || '');

          const btn = document.createElement('button');
          btn.className = 'compare-related-button';
          btn.type = 'submit';
          btn.innerHTML = 'Analyze &amp; Compare <span>→</span>';
          form.appendChild(btn);

          const fb = document.createElement('div');
          fb.className = 'related-compare-feedback';
          fb.setAttribute('aria-live', 'polite');

          wrap.appendChild(form);
          wrap.appendChild(fb);
          bindRelatedCompareForm(form);
          grid.appendChild(wrap);
        });
        liveRelatedContainer.appendChild(grid);
      })
      .catch(() => {
        liveRelatedContainer.textContent = 'Unable to load live related headlines right now.';
      });
  }
}
