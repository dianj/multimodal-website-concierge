// The client's website, drawn from the JSON site state with DOM nodes only (text is never parsed as HTML).
// Used by the live preview (index.html) and inlined into an exported version (concierge/export.py).

// Website text fields use plain-text paragraphs: a blank line starts a new <p>,
// a single line break stays inside the paragraph. Text is never parsed as HTML.
function paragraphs(text, pStyle = '') {
    const wrap = document.createElement('div');
    const parts = String(text ?? '').split(/\n\s*\n/).map(p => p.trim()).filter(Boolean);
    parts.forEach((part, i) => {
        const p = document.createElement('p');
        p.style.cssText = pStyle;
        p.style.whiteSpace = 'pre-line';
        if (i > 0) p.style.marginTop = '0.75em';
        p.textContent = part;
        wrap.appendChild(p);
    });
    return wrap;
}

// --- Site theme (Light / Dark / Auto) ---
// The visitor's choice ('light' | 'dark' | 'auto') is stored in localStorage.
// Without a choice, dark_mode.default_mode applies; 'auto' follows the OS setting live.
const SITE_THEME_KEY = 'siteThemePreference';
const darkQuery = window.matchMedia('(prefers-color-scheme: dark)');
let lastSiteState = null;

function visitorThemeChoice(theme) {
    const pref = localStorage.getItem(SITE_THEME_KEY);
    if (['light', 'dark', 'auto'].includes(pref)) return pref;
    return (theme.dark_mode && theme.dark_mode.default_mode) || 'auto';
}

function effectiveSiteMode(theme) {
    if (!theme.dark_mode || !theme.dark_mode.enabled) return 'light';
    const choice = visitorThemeChoice(theme);
    if (choice === 'auto') return darkQuery.matches ? 'dark' : 'light';
    return choice;
}

function setSiteTheme(choice) {
    localStorage.setItem(SITE_THEME_KEY, choice);
    renderSite(lastSiteState);
}

// Segmented Light / Dark / Auto control. `compact` shows icons only (corner position).
function buildThemeSwitcher(theme, palette, compact) {
    const choice = visitorThemeChoice(theme);
    const group = document.createElement('div');
    group.className = 'theme-switcher' + (compact ? ' compact' : '');
    group.setAttribute('role', 'radiogroup');
    group.setAttribute('aria-label', 'Color theme');
    const options = [
        ['light', '☀️', 'Light'],
        ['dark', '🌙', 'Dark'],
        ['auto', '💻', 'Auto'],
    ];
    for (const [value, icon, label] of options) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.setAttribute('role', 'radio');
        btn.setAttribute('aria-checked', String(choice === value));
        btn.title = value === 'auto' ? 'Auto — follow your device setting' : `${label} mode`;
        btn.textContent = compact ? icon : `${icon} ${label}`;
        btn.style.color = palette.text_color;
        if (choice === value) {
            btn.style.background = palette.primary_color;
            btn.style.color = '#ffffff';
        }
        btn.onclick = () => setSiteTheme(value);
        group.appendChild(btn);
    }
    return group;
}

// --- Hover effects ---
// Built from whitelisted, server-validated values; re-validated here before going into CSS.
const HOVER_TARGETS = {
    cta_button: { selector: '#siteRoot .cta-btn', focus: true },
    service_cards: { selector: '#siteRoot .service-card', focus: false },
    hero_image: { selector: '#siteRoot .hero-img', focus: false },
    slider_arrows: { selector: '#siteRoot .slider-arrow', focus: true },
};
const HOVER_SHADOW_CSS = {
    none: 'none',
    soft: '0 4px 12px rgba(0,0,0,0.15)',
    medium: '0 8px 24px rgba(0,0,0,0.22)',
    strong: '0 14px 36px rgba(0,0,0,0.32)',
};
const isHex = v => typeof v === 'string' && /^#[0-9a-fA-F]{6}$/.test(v);
const clampNum = (v, lo, hi, dflt) => (typeof v === 'number' && isFinite(v)) ? Math.min(hi, Math.max(lo, v)) : dflt;

function applyHoverStyles(theme, palette) {
    let styleEl = document.getElementById('siteHoverStyles');
    if (!styleEl) {
        styleEl = document.createElement('style');
        styleEl.id = 'siteHoverStyles';
        document.head.appendChild(styleEl);
    }
    const effects = theme.hover_effects || {};
    const rules = [];
    const motionSelectors = [];
    for (const [element, target] of Object.entries(HOVER_TARGETS)) {
        const fx = effects[element];
        if (!fx || !fx.enabled) continue;
        const sel = target.selector;
        const hoverSel = target.focus ? `${sel}:hover, ${sel}:focus-visible` : `${sel}:hover`;
        const ms = clampNum(fx.duration_ms, 100, 600, 200);
        rules.push(`${sel} { transition: transform ${ms}ms ease, box-shadow ${ms}ms ease, background-color ${ms}ms ease, border-color ${ms}ms ease, background-image ${ms}ms ease; }`);
        const decl = [];
        const lift = clampNum(fx.lift_px, 0, 12, 0);
        const scale = clampNum(fx.scale, 1, 1.1, 1);
        if (lift || scale !== 1) {
            decl.push(`transform: translateY(-${lift}px) scale(${scale});`);
            motionSelectors.push(sel);
        }
        if (fx.shadow && HOVER_SHADOW_CSS[fx.shadow] && fx.shadow !== 'none') decl.push(`box-shadow: ${HOVER_SHADOW_CSS[fx.shadow]};`);
        if (isHex(fx.background_color)) decl.push(`background-color: ${fx.background_color} !important;`);
        if (isHex(fx.border_color)) {
            // Keep the colored top accent bar; only recolor the other sides.
            const c = hexToRgba(fx.border_color, clampNum(fx.border_opacity, 0.05, 1, 1));
            decl.push(`border-left-color: ${c} !important; border-right-color: ${c} !important; border-bottom-color: ${c} !important;`);
        }
        const tint = clampNum(fx.tint_opacity, 0, 0.2, 0);
        if (tint > 0 && isHex(palette.primary_color)) {
            const c = hexToRgba(palette.primary_color, tint);
            decl.push(`background-image: linear-gradient(${c}, ${c});`);
        }
        if (decl.length) rules.push(`${hoverSel} { ${decl.join(' ')} }`);
    }
    if (motionSelectors.length) {
        rules.push(`@media (prefers-reduced-motion: reduce) { ${motionSelectors.join(', ')} { transition: none !important; transform: none !important; } }`);
    }
    styleEl.textContent = rules.join('\n');
}

function hexToRgba(hex, alpha) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

function activePalette(theme, mode) {
    if (mode === 'dark') {
        const d = theme.dark_mode;
        return { background_color: d.background_color, text_color: d.text_color, primary_color: d.primary_color };
    }
    return { background_color: theme.background_color, text_color: theme.text_color, primary_color: theme.primary_color };
}

// Auto mode reacts live when the visitor's OS switches between light and dark.
darkQuery.addEventListener('change', () => {
    if (lastSiteState && visitorThemeChoice(lastSiteState.theme) === 'auto') renderSite(lastSiteState);
});

// --- Testimonials slider ---
let sliderIndex = 0;
let sliderTimer = null;

function buildTestimonialsSlider(s, palette, radius) {
    const items = s.items || [];
    const quoteBlock = item => {
        const wrap = document.createElement('div');
        const quote = document.createElement('blockquote');
        quote.style.cssText = 'font-style:italic;margin:14px 0;font-size:17px';
        quote.appendChild(paragraphs(`"${item.quote}"`));
        const author = document.createElement('strong');
        author.textContent = `— ${item.author}`;
        wrap.append(quote, author);
        return wrap;
    };
    if (items.length <= 1) return items.length ? quoteBlock(items[0]) : document.createElement('div');

    sliderIndex = Math.min(sliderIndex, items.length - 1);
    const slider = document.createElement('div');
    slider.className = 'slider';
    const viewport = document.createElement('div');
    viewport.className = 'slider-viewport';
    const track = document.createElement('div');
    track.className = 'slider-track';
    items.forEach(item => {
        const slide = document.createElement('div');
        slide.className = 'slide';
        slide.appendChild(quoteBlock(item));
        track.appendChild(slide);
    });
    viewport.appendChild(track);

    const controls = document.createElement('div');
    controls.className = 'slider-controls';
    const mkArrow = (label, delta) => {
        const b = document.createElement('button');
        b.className = 'slider-arrow';
        b.textContent = label;
        b.style.background = palette.primary_color;
        b.style.borderRadius = radius;
        b.setAttribute('aria-label', delta < 0 ? 'Previous testimonial' : 'Next testimonial');
        b.onclick = () => { go(sliderIndex + delta); restart(); };
        return b;
    };
    const dots = document.createElement('div');
    dots.className = 'slider-dots';
    const dotEls = items.map((_, i) => {
        const d = document.createElement('button');
        d.className = 'slider-dot';
        d.setAttribute('aria-label', `Testimonial ${i + 1}`);
        d.onclick = () => { go(i); restart(); };
        dots.appendChild(d);
        return d;
    });
    controls.append(mkArrow('‹', -1), dots, mkArrow('›', 1));
    slider.append(viewport, controls);

    function go(i) {
        sliderIndex = (i + items.length) % items.length;
        track.style.transform = `translateX(-${sliderIndex * 100}%)`;
        dotEls.forEach((d, k) => { d.style.background = k === sliderIndex ? palette.primary_color : 'rgba(127,127,127,0.35)'; });
    }
    const seconds = Number(s.autoplay_seconds ?? 6);
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    function restart() {
        clearInterval(sliderTimer);
        if (seconds > 0 && !reduceMotion) sliderTimer = setInterval(() => go(sliderIndex + 1), seconds * 1000);
    }
    slider.addEventListener('mouseenter', () => clearInterval(sliderTimer));
    slider.addEventListener('mouseleave', restart);
    go(sliderIndex);
    restart();
    return slider;
}

// Draws the site state into #siteRoot: the live preview in the app, the page itself in an exported version.
function renderSite(state) {
    lastSiteState = state;
    clearInterval(sliderTimer);
    const root = document.getElementById('siteRoot');
    const mode = effectiveSiteMode(state.theme);
    const t = { ...state.theme, ...activePalette(state.theme, mode) };
    root.style.backgroundColor = t.background_color;
    root.style.color = t.text_color;
    root.style.borderRadius = t.border_radius;
    root.dataset.mode = mode;
    applyHoverStyles(state.theme, t);
    const dark = state.theme.dark_mode || {};
    const switcherPos = dark.enabled ? (dark.switcher_position || 'corner') : null;
    root.classList.toggle('has-toggle', switcherPos === 'corner');
    root.replaceChildren();

    if (switcherPos === 'corner') {
        const corner = buildThemeSwitcher(state.theme, t, true);
        corner.classList.add('corner');
        root.appendChild(corner);
    } else if (switcherPos === 'top_bar') {
        const bar = document.createElement('div');
        bar.className = 'theme-bar';
        const label = document.createElement('span');
        label.textContent = 'Appearance';
        bar.append(label, buildThemeSwitcher(state.theme, t, false));
        root.appendChild(bar);
    }

    for (const secKey of state.section_order) {
        const s = state.sections[secKey];
        if (secKey === 'hero') {
            const section = document.createElement('div');
            section.className = 'site-section';
            const title = document.createElement('h1');
            title.style.cssText = 'font-size:28px;margin-bottom:10px';
            title.textContent = s.title;
            const subtitle = paragraphs(s.subtitle, 'opacity:0.85;font-size:16px');
            const cta = document.createElement('a');
            cta.href = '#';
            cta.className = 'cta-btn';
            cta.style.background = t.primary_color;
            cta.style.borderRadius = t.border_radius;
            cta.textContent = s.cta_text;
            const image = document.createElement('img');
            image.src = s.image_url;
            image.alt = s.image_alt || '';
            image.className = 'hero-img';
            image.style.borderRadius = t.border_radius;
            section.append(title, subtitle, cta, image);
            root.appendChild(section);
        } else if (secKey === 'services') {
            const section = document.createElement('div');
            section.className = 'site-section';
            const heading = document.createElement('h2');
            heading.textContent = s.heading;
            const grid = document.createElement('div');
            grid.className = 'services-grid';
            const cs = (state.theme.card_style || {})[mode] || {};
            s.items.forEach(item => {
                const card = document.createElement('div');
                card.className = 'service-card';
                card.style.borderRadius = t.border_radius;
                if (cs.border_color) {
                    card.style.border = `${cs.border_width || '1px'} solid ${hexToRgba(cs.border_color, cs.border_opacity ?? 1)}`;
                }
                if (cs.background_color) card.style.background = cs.background_color;
                card.style.borderTop = `4px solid ${t.primary_color}`;
                const name = document.createElement('h3');
                name.style.marginBottom = '6px';
                name.textContent = item.name;
                const desc = paragraphs(item.desc, 'font-size:14px;opacity:0.8');
                card.append(name, desc);
                grid.appendChild(card);
            });
            section.append(heading, grid);
            root.appendChild(section);
        } else if (secKey === 'testimonials') {
            const section = document.createElement('div');
            section.className = 'site-section';
            section.style.background = 'rgba(127,127,127,0.07)';
            const heading = document.createElement('h2');
            heading.textContent = s.heading;
            section.append(heading, buildTestimonialsSlider(s, t, t.border_radius));
            root.appendChild(section);
        } else if (secKey === 'contact') {
            const section = document.createElement('div');
            section.className = 'site-section';
            const heading = document.createElement('h2');
            heading.textContent = s.heading;
            const details = document.createElement('p');
            details.style.marginTop = '10px';
            details.textContent = `${s.email} | ${s.phone}`;
            const hours = paragraphs(s.working_hours, 'opacity:0.8');
            hours.style.marginTop = '6px';
            section.append(heading, details, hours);
            if (switcherPos === 'contact') {
                const row = document.createElement('div');
                row.className = 'theme-row';
                const label = document.createElement('span');
                label.textContent = 'Appearance:';
                row.append(label, buildThemeSwitcher(state.theme, t, false));
                section.appendChild(row);
            }
            root.appendChild(section);
        }
    }
}
