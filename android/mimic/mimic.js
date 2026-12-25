/* Mimic harness: renders the Android MX5 app in a browser at the car's 700x367dp panel
 * (or as the narrow phone shell with its drawer).
 *
 * Two jobs. First, turn the tokens extracted from Palette.java into CSS custom properties,
 * so the colors here are the app's colors and not a second copy of them. Second, build
 * the shell and the ten screens as DOM, mirroring the Java view code's structure. The
 * rail, drawer, settings and LED controls are clickable so the preview behaves like the
 * installed app.
 *
 * The parts that mirror Java deliberately keep the Java shape and names (panel, grid,
 * stat, bar, wash, pageGlow) so that reading one next to the other is easy. Where the
 * layout here and the layout in Ui.java could disagree, the Java is right and this is the
 * thing to fix.
 *
 * URL parameters, for driving it from Playwright without any clicking:
 *   ?screen=rpm&scheme=ocean&mode=light&narrow=1&offline=1
 *   ?edge=0            left inset in dp; default 64, mirroring MainActivity
 *   ?headunit=1&bar=80 draw the head unit's own button bar over the left edge
 *   ?canvas=800x480    the old, too-tall canvas, for a side-by-side
 *   ?all=1             every screen at half scale
 */
(function () {
  'use strict';

  var T = window.MX5_TOKENS;
  if (!T) {
    document.body.textContent = 'tokens.js missing: run extract_tokens.py first.';
    return;
  }

  // ---------------------------------------------------------------- color maths
  // Mirrors Palette.mix / lift / sink / alpha exactly, in sRGB with integer rounding,
  // because a mismatch here would make the harness subtly wrong rather than obviously so.

  function comps(v) {
    return { a: (v >>> 24) & 255, r: (v >>> 16) & 255, g: (v >>> 8) & 255, b: v & 255 };
  }

  function pack(a, r, g, b) {
    return (((a & 255) << 24) | ((r & 255) << 16) | ((g & 255) << 8) | (b & 255)) >>> 0;
  }

  function mix(c1, c2, t) {
    var x = comps(c1), y = comps(c2), u = 1 - t;
    return pack(Math.round(x.a * u + y.a * t), Math.round(x.r * u + y.r * t),
                Math.round(x.g * u + y.g * t), Math.round(x.b * u + y.b * t));
  }

  var WHITE = 0xFFFFFFFF, BLACK = 0xFF000000;

  function lift(c, t) { return mix(c, WHITE, t); }
  function sink(c, t) { return mix(c, BLACK, t); }
  function withAlpha(c, a) { var x = comps(c); return pack(Math.round(255 * a), x.r, x.g, x.b); }

  function css(c, alphaOverride) {
    var x = comps(c);
    var a = alphaOverride === undefined ? x.a / 255 : alphaOverride;
    return 'rgba(' + x.r + ', ' + x.g + ', ' + x.b + ', ' + a.toFixed(3) + ')';
  }

  function hexToInt(h) { return parseInt(h, 16) >>> 0; }

  /** Lowercase rrggbb, or the fallback when the input is not one. */
  function normHex(v, fallback) {
    var s = String(v || '').trim().toLowerCase().replace('#', '');
    return /^[0-9a-f]{6}$/.test(s) ? s : fallback;
  }

  // ---------------------------------------------------------------------- palette

  function palette(schemeId, dark, customA, customB) {
    var s = null;
    if (schemeId === 'custom') {
      // Mirrors Palette.scheme("custom"): the owner's pair stands in for a preset's seeds.
      s = { id: 'custom', name: 'Custom',
            a: '0xff' + normHex(customA, '00c1c1'),
            b: '0xff' + normHex(customB, 'ff379b') };
    } else {
      for (var i = 0; i < T.schemes.length; i++) {
        if (T.schemes[i].id === schemeId) { s = T.schemes[i]; }
      }
    }
    if (!s) { s = T.schemes[0]; }

    var amt = T.fractions.seedAmount;
    var a = hexToInt(s.a), b = hexToInt(s.b);
    var accent = dark ? lift(a, amt) : sink(a, amt);
    var primary = dark ? lift(b, amt) : sink(b, amt);

    var base = T.modes[dark ? 'dark' : 'light'];
    var mode = dark ? 0 : 1;                   // index into the two-value fractions

    var page = hexToInt(base.page);
    var panel = hexToInt(base.panel);

    return {
      id: s.id, name: s.name, dark: dark,
      page: page,
      pageGlow: mix(page, accent, T.fractions.pageGlow[mode]),
      panel: panel,
      panelStroke: hexToInt(base.panelStroke),
      panelHead: mix(panel, accent, T.fractions.panelHead[mode]),
      tile: hexToInt(base.tile),
      hairline: hexToInt(base.hairline),
      text: hexToInt(base.text),
      textDim: hexToInt(base.textDim),
      track: hexToInt(base.track),
      accent: accent,
      primary: primary,
      alert: hexToInt(T.fixed.alert),
      good: hexToInt(T.fixed.good),
      bad: hexToInt(T.fixed.bad),
      warn: hexToInt(T.fixed.warn),
      washAccent: withAlpha(accent, T.fractions.wash[mode]),
      washGood: withAlpha(hexToInt(T.fixed.good), T.fractions.wash[mode]),
      washBad: withAlpha(hexToInt(T.fixed.bad), T.fractions.wash[mode]),
      washWarn: withAlpha(hexToInt(T.fixed.warn), T.fractions.wash[mode])
    };
  }

  function applyTheme(el, p, narrow) {
    var dark = p.dark;
    // Editorial glass tokens, mirroring Palette.java's glass/ground helpers.
    var groundTop = mix(p.page, p.accent, dark ? 0.26 : 0.10);
    var groundBottom = mix(p.page, p.primary, dark ? 0.30 : 0.12);
    var glassTop = withAlpha(mix(p.panel, p.accent, dark ? 0.10 : 0.04), dark ? 0.80 : 0.88);
    var glassLow = withAlpha(p.panel, dark ? 0.68 : 0.80);
    var glassEdge = withAlpha(mix(p.panelStroke, p.accent, dark ? 0.22 : 0.10), dark ? 0.95 : 0.90);
    var tileTop = withAlpha(mix(p.tile, p.accent, dark ? 0.15 : 0.05), dark ? 0.86 : 0.92);
    var tileLow = withAlpha(p.tile, dark ? 0.70 : 0.82);
    var tileEdge = withAlpha(p.panelStroke, dark ? 0.80 : 0.90);
    var vars = {
      '--page': css(p.page),
      '--page-glow': css(p.pageGlow),
      '--ground-top': css(groundTop),
      '--ground-bottom': css(groundBottom),
      '--panel': css(p.panel),
      '--panel-head': css(p.panelHead),
      '--panel-accent': css(p.accent),
      '--glass-top': css(glassTop),
      '--glass-low': css(glassLow),
      '--glass-edge': css(glassEdge),
      '--tile': css(p.tile),
      '--tile-top': css(tileTop),
      '--tile-low': css(tileLow),
      '--tile-edge': css(tileEdge),
      '--orb-a': css(p.accent),
      '--orb-b': css(p.primary),
      '--orb-c': css(mix(p.accent, p.primary, 0.50)),
      '--orb-opacity': dark ? '0.55' : '0.38',
      '--on-accent': css(dark ? 0xFF0B1220 : 0xFFFFFFFF),
      '--scrim': css(withAlpha(mix(p.page, 0xFF000000, dark ? 0.55 : 0.35), 0.72)),
      '--hairline': css(p.hairline),
      '--text': css(p.text),
      '--text-dim': css(p.textDim),
      '--track': css(p.track),
      '--accent': css(p.accent),
      '--primary': css(p.primary),
      '--good': css(p.good),
      '--bad': css(p.bad),
      '--warn': css(p.warn),
      '--wash-accent': css(p.washAccent),
      '--wash-good': css(p.washGood),
      '--wash-bad': css(p.washBad),
      '--wash-warn': css(p.washWarn),
      '--type-display': (narrow ? T.type.PHONE_TYPE_DISPLAY : T.type.TYPE_DISPLAY) + 'px',
      '--type-title': (narrow ? T.type.PHONE_TYPE_TITLE : T.type.TYPE_TITLE) + 'px',
      '--type-value': (narrow ? T.type.PHONE_TYPE_VALUE : T.type.TYPE_VALUE) + 'px',
      '--type-body': (narrow ? T.type.PHONE_TYPE_BODY : T.type.TYPE_BODY) + 'px',
      '--type-label': (narrow ? T.type.PHONE_TYPE_LABEL : T.type.TYPE_LABEL) + 'px',
      '--type-eyebrow': (narrow ? T.type.PHONE_TYPE_EYEBROW : T.type.TYPE_EYEBROW) + 'px',
      '--s1': T.space.S1 + 'px',
      '--s2': T.space.S2 + 'px',
      '--s3': T.space.S3 + 'px',
      '--s4': T.space.S4 + 'px',
      '--s5': T.space.S5 + 'px',
      '--s6': T.space.S6 + 'px',
      '--s7': T.space.S7 + 'px'
    };
    Object.keys(vars).forEach(function (k) { el.style.setProperty(k, vars[k]); });
  }

  // ------------------------------------------------------------------- dom helpers

  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) { n.className = cls; }
    if (text !== undefined && text !== null) { n.textContent = text; }
    return n;
  }

  function tile(cap, val, unit, cls, fill) {
    var t = el('div', 'tile');
    t.appendChild(el('div', 'caption', cap));
    var row = el('div', 'value-row');
    row.appendChild(el('div', 'value' + (cls ? ' ' + cls : ''), val));
    if (unit) { row.appendChild(el('div', 'unit', unit)); }
    t.appendChild(row);
    if (fill) { /* grid rows handle stretching */ }
    return t;
  }

  function tileRow(tiles, fill) {
    var r = el('div', 'row' + (fill ? ' fill' : ''));
    tiles.forEach(function (t) { r.appendChild(t); });
    return r;
  }

  /** A status tile mirroring Ui.Stat.asStatus(): the label is the loud thing and the
   * state is a small tinted pill underneath it. */
  function statusTile(cap, val, cls) {
    var t = el('div', 'tile status-tile');
    t.appendChild(el('div', 'caption', cap));
    t.appendChild(el('div', 'status-pill' + (cls ? ' ' + cls : ''), val));
    return t;
  }

  function barBlock(label, pct, text) {
    var b = el('div', 'bar-block');
    var head = el('div', 'bar-head');
    head.appendChild(el('span', null, label));
    head.appendChild(el('span', 'val', text));
    b.appendChild(head);
    var track = el('div', 'bar-track');
    var fill = el('div', 'bar-fill');
    fill.style.width = Math.max(0, Math.min(100, pct)) + '%';
    track.appendChild(fill);
    b.appendChild(track);
    return b;
  }

  function panel(title, eyebrow, accentVar, scroll) {
    var p = el('div', 'panel');
    var head = el('div', 'panel-head');
    var eb = el('div', 'panel-eyebrow', eyebrow);
    var tt = el('div', 'panel-title', title);
    if (accentVar && accentVar !== 'accent') { tt.style.color = 'var(--' + accentVar + ')'; }
    head.appendChild(eb);
    head.appendChild(tt);
    p.appendChild(head);
    // Mirrors Ui.Panel.setBodyScrolls(true): System, Roof and Settings are taller
    // than the 367dp car panel and scroll instead of clipping their last row.
    var body = el('div', 'panel-body' + (scroll ? ' scroll' : ''));
    p.appendChild(body);
    p.body = body;
    return p;
  }

  function sliderBlock(label, value, min, max, color, unit) {
    var b = el('div', 'slider-block');
    b.dataset.min = min;
    b.dataset.max = max;
    b.dataset.value = value;
    var head = el('div', 'slider-head');
    head.appendChild(el('span', null, label));
    var v = el('span', 'val', value + (unit || ''));
    v.style.color = 'var(--' + (color || 'accent') + ')';
    head.appendChild(v);
    b.appendChild(head);

    var track = el('div', 'slider-track');
    var knob = el('div', 'slider-knob');
    knob.style.left = ((value - min) / (max - min) * 100) + '%';
    knob.style.background = 'var(--' + (color || 'accent') + ')';
    track.appendChild(knob);
    b.appendChild(track);
    return b;
  }

  /** Saturation and brightness, as the percentages the phone's color rows show. */
  function hsvOf(hex) {
    var n = parseInt(hex, 16) || 0;
    var r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
    var max = Math.max(r, g, b), min = Math.min(r, g, b);
    var s = max === 0 ? 0 : (max - min) / max;
    return { s: Math.round(s * 100), v: Math.round(max * 100) };
  }

  /**
   * One arbitrary-color row. The browser's color input gives a full HSV picker
   * (hue, saturation and value/brightness) for any stop, matching the phone's
   * custom HSV dialog; the global Brightness slider in the Strip section is the
   * master scale on top of every stop's own brightness.
   */
  function colorRow(label, hex) {
    var r = el('div', 'swatch-row');
    r.appendChild(el('span', 'swatch-label', label));
    var input = document.createElement('input');
    input.type = 'color';
    input.className = 'color-input';
    input.value = '#' + hex;
    input.setAttribute('aria-label', label + ' color');
    var sv = el('span', 'swatch-sv');
    function sync() {
      var hsv = hsvOf(input.value.slice(1));
      sv.textContent = 'Sat ' + hsv.s + '% \u00b7 Bright ' + hsv.v + '%';
    }
    sync();
    input.addEventListener('input', sync);
    r.appendChild(sv);
    r.appendChild(input);
    return r;
  }

  function pillRow(label, on) {
    var r = el('div', 'pill-row');
    r.appendChild(el('span', null, label));
    r.appendChild(el('span', 'switch ' + (on ? 'on' : 'off'), on ? 'ON' : 'OFF'));
    return r;
  }

  function chips(names, selected) {
    var c = el('div', 'chips');
    names.forEach(function (n, i) {
      c.appendChild(el('div', 'chip' + (i === selected ? ' on' : ''), n));
    });
    return c;
  }

  /** Every scheme in one grid; mirrors SettingsScreen.schemePicker(). */
  function schemeGrid(opts) {
    var grid = el('div', 'scheme-grid');
    var all = T.schemes.concat([{ id: 'custom', name: 'Custom',
      a: '0xff' + opts.customA, b: '0xff' + opts.customB }]);
    all.forEach(function (s) {
      var on = s.id === opts.scheme;
      var cell = el('div', 'scheme-option' + (on ? ' on' : ''));
      cell.dataset.scheme = s.id;
      var strip = el('div', 'scheme-strip');
      var a = parseInt(s.a, 16) & 0xFFFFFF;
      var b = parseInt(s.b, 16) & 0xFFFFFF;
      strip.style.background = 'linear-gradient(90deg, rgb(' + ((a >> 16) & 255) + ',' +
        ((a >> 8) & 255) + ',' + (a & 255) + '), rgb(' + ((b >> 16) & 255) + ',' +
        ((b >> 8) & 255) + ',' + (b & 255) + '))';
      cell.appendChild(strip);
      cell.appendChild(el('div', 'scheme-name', s.name));
      grid.appendChild(cell);
    });
    if (opts.scheme === 'custom') {
      // Mirrors SettingsScreen's two colour rows under the grid when Custom is active.
      var wrap = el('div');
      wrap.style.gridColumn = '1 / -1';
      [['COLOR A', opts.customA, 'customA'], ['COLOR B', opts.customB, 'customB']]
        .forEach(function (c) {
          var row = colorRow(c[0], c[1]);
          var input = row.querySelector('input');
          input.addEventListener('change', function () {
            var change = {};
            change[c[2]] = input.value.slice(1);
            renderWith(change);
          });
          wrap.appendChild(row);
        });
      grid.appendChild(wrap);
    }
    return grid;
  }

  function sectionLabel(text, gap) {
    return el('div', 'section-label' + (gap ? ' gap' : ''), text);
  }

  // -------------------------------------------------------------------- gauges

  /** 270 degrees from 135, same geometry as GaugeView.java. */
  function gaugeSvg(rpm, shift, redline, max) {
    var size = 232, cx = size / 2, cy = size / 2;
    var r = size * 0.44;
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    // Sized by CSS, not by attributes, so the dial fills its column rather than
    // floating in the middle of it.
    svg.setAttribute('viewBox', '0 0 ' + size + ' ' + size);
    svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');

    function polar(angleDeg, radius) {
      var rad = angleDeg * Math.PI / 180;
      return [cx + Math.cos(rad) * radius, cy + Math.sin(rad) * radius];
    }

    function arc(from, to, width, color, cap) {
      var p1 = polar(from, r), p2 = polar(to, r);
      var large = (to - from) > 180 ? 1 : 0;
      var path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', 'M ' + p1[0] + ' ' + p1[1] +
        ' A ' + r + ' ' + r + ' 0 ' + large + ' 1 ' + p2[0] + ' ' + p2[1]);
      path.setAttribute('fill', 'none');
      path.setAttribute('stroke', color);
      path.setAttribute('stroke-width', width);
      path.setAttribute('stroke-linecap', cap || 'round');
      svg.appendChild(path);
    }

    // track, then the filled portion, then the shift and redline marks
    arc(135, 405, 9, 'var(--track)');
    var frac = Math.max(0, Math.min(1, rpm / max));
    if (frac > 0.001) { arc(135, 135 + 270 * frac, 9, 'var(--accent)'); }

    var shiftFrac = shift / max, redFrac = redline / max;
    arc(135 + 270 * shiftFrac, 135 + 270 * shiftFrac + 0.8, 9, 'var(--warn)', 'butt');
    arc(135 + 270 * redFrac, 405, 9, 'var(--bad)');

    // graduations
    for (var v = 0; v <= max; v += 500) {
      var major = (v % 1000 === 0);
      var a = 135 + 270 * (v / max);
      var p1 = polar(a, size * 0.345), p2 = polar(a, size * (major ? 0.295 : 0.32));
      var line = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      line.setAttribute('x1', p1[0]); line.setAttribute('y1', p1[1]);
      line.setAttribute('x2', p2[0]); line.setAttribute('y2', p2[1]);
      line.setAttribute('stroke', major ? 'var(--text-dim)' : 'var(--track)');
      line.setAttribute('stroke-width', major ? 1.6 : 1);
      svg.appendChild(line);
    }

    // needle, stopped short of the graduations
    var na = 135 + 270 * frac;
    var hub = polar(na, size * 0.30);
    var needle = document.createElementNS('http://www.w3.org/2000/svg', 'line');
    needle.setAttribute('x1', cx); needle.setAttribute('y1', cy);
    needle.setAttribute('x2', hub[0]); needle.setAttribute('y2', hub[1]);
    needle.setAttribute('stroke', frac >= shiftFrac ? 'var(--bad)' : 'var(--accent)');
    needle.setAttribute('stroke-width', size * 0.02);
    needle.setAttribute('stroke-linecap', 'round');
    svg.appendChild(needle);

    var dot = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    dot.setAttribute('cx', cx); dot.setAttribute('cy', cy);
    dot.setAttribute('r', size * 0.045);
    dot.setAttribute('fill', 'var(--accent)');
    svg.appendChild(dot);

    function text(y, content, sizePx, color, weight) {
      var t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      t.setAttribute('x', cx); t.setAttribute('y', y);
      t.setAttribute('text-anchor', 'middle');
      t.setAttribute('fill', color);
      t.setAttribute('font-size', sizePx);
      t.setAttribute('font-weight', weight || 600);
      t.setAttribute('font-family', 'Segoe UI, Roboto, sans-serif');
      t.textContent = content;
      svg.appendChild(t);
    }

    text(cy + size * 0.315, String(Math.round(rpm)), size * 0.22, 'var(--accent)', 700);
    text(cy + size * 0.44, 'shift ' + shift + '  redline ' + redline, size * 0.05,
         'var(--text-dim)', 600);
    text(cy - size * 0.10, 'RPM', size * 0.055, 'var(--text-dim)', 600);

    return svg;
  }

  function gforceSvg(gLat, gLong, peak) {
    var size = 232, cx = size / 2, cy = size / 2, range = 1.2, outer = size * 0.38;
    var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('viewBox', '0 0 ' + size + ' ' + size);
    svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');

    function circle(radius, color, width, dash, fill) {
      var c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      c.setAttribute('cx', cx); c.setAttribute('cy', cy); c.setAttribute('r', radius);
      c.setAttribute('fill', fill || 'none');
      c.setAttribute('stroke', color);
      c.setAttribute('stroke-width', width);
      if (dash) { c.setAttribute('stroke-dasharray', dash); }
      svg.appendChild(c);
      return c;
    }

    function line(x1, y1, x2, y2, color, width, opacity) {
      var l = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      l.setAttribute('x1', x1); l.setAttribute('y1', y1);
      l.setAttribute('x2', x2); l.setAttribute('y2', y2);
      l.setAttribute('stroke', color);
      l.setAttribute('stroke-width', width);
      if (opacity !== undefined) { l.setAttribute('opacity', opacity); }
      svg.appendChild(l);
    }

    function label(x, y, text, color) {
      var t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
      t.setAttribute('x', x); t.setAttribute('y', y);
      t.setAttribute('text-anchor', 'middle');
      t.setAttribute('fill', color);
      t.setAttribute('font-size', size * 0.05);
      t.setAttribute('font-weight', 700);
      t.setAttribute('letter-spacing', '0.08em');
      t.setAttribute('font-family', 'Segoe UI, Roboto, sans-serif');
      t.textContent = text;
      svg.appendChild(t);
    }

    // A pad behind the rings. Without it the dial was thin gray circles adrift in a large
    // empty square, which read as an unfinished panel rather than an instrument.
    circle(outer, 'none', 0, null, 'var(--tile)');

    circle(outer * (0.4 / range), 'var(--track)', 1.5, '3 3');
    circle(outer * (0.8 / range), 'var(--track)', 1.5, '3 3');
    circle(outer, 'var(--hairline)', 2);

    // The axes, then the labels that make them mean something.
    line(cx - outer, cy, cx + outer, cy, 'var(--hairline)', 1);
    line(cx, cy - outer, cx, cy + outer, 'var(--hairline)', 1);
    label(cx, cy - outer - 10, 'ACCEL', 'var(--text-dim)');
    label(cx, cy + outer + 20, 'BRAKE', 'var(--text-dim)');
    label(cx - outer - 16, cy + 5, 'L', 'var(--text-dim)');
    label(cx + outer + 16, cy + 5, 'R', 'var(--text-dim)');

    var px = cx + (gLat / range) * outer;
    var py = cy - (gLong / range) * outer;

    // The vector from rest to the current load, so the direction is legible and not just
    // the position of a dot.
    line(cx, cy, px, py, 'var(--accent)', 2, 0.5);

    var d = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    d.setAttribute('cx', px); d.setAttribute('cy', py);
    d.setAttribute('r', size * 0.055);
    d.setAttribute('fill', 'var(--accent)');
    svg.appendChild(d);

    // The peak magnitude, as a ring from rest rather than around the dot: it is a distance
    // from zero g, and centring it on the current point would read as a tolerance band.
    if (peak > 0) {
      var pk = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      pk.setAttribute('cx', cx); pk.setAttribute('cy', cy);
      pk.setAttribute('r', outer * (peak / range));
      pk.setAttribute('fill', 'none');
      pk.setAttribute('stroke', 'var(--warn)');
      pk.setAttribute('stroke-width', 1.5);
      pk.setAttribute('stroke-dasharray', '4 3');
      svg.appendChild(pk);
    }

    return svg;
  }

  function gaugeWrap(svg) {
    var w = el('div', 'gauge-wrap');
    w.appendChild(svg);
    return w;
  }

  /**
   * The readout column beside a dial: full-width tiles, all the same shape, sharing the
   * height evenly. The old layout mixed a 2-up row with a full-width one, which made the
   * odd row look like a mistake rather than a hierarchy.
   */
  function statColumn(stats) {
    var c = el('div', 'stat-column');
    stats.forEach(function (s) {
      c.appendChild(tile(s[0], s[1], s[2], s[3]));
    });
    return c;
  }

  /**
   * The Overview gear ladder, mirroring GearRpmView.java. Values are the same driveline
   * math the Java view uses, evaluated at the sample speed (38 mph) and highlighted with
   * the same current / sweet-spot / over-rev rules.
   */
  var GEAR_RATIOS = [0, 3.760, 2.269, 1.645, 1.187, 1.000, 0.843];
  function gearLadder(o, follow) {
    var wrap = el('div', 'gear-wrap' + (follow ? ' follow' : ''));
    var head = el('div', 'gear-head');
    head.appendChild(el('div', 'gear-title', 'RPM BY GEAR'));
    head.appendChild(el('div', 'gear-hint', o ? 'waiting for speed' : 'at this speed'));
    wrap.appendChild(head);
    var row = el('div', 'gear-ladder');
    var base = 4.10 * 63360 / (Math.PI * 24.3 * 60);
    for (var g = 1; g <= 6; g++) {
      var cell = el('div', 'gear-cell' + (g === 4 ? ' on' : ''));
      cell.appendChild(el('div', 'g', String(g)));
      var text;
      if (o) {
        text = '\u2013';
      } else {
        var rpm = Math.round(38 * GEAR_RATIOS[g] * base);
        if (rpm > 7000) { cell.className += ' over'; }
        else if (rpm >= 2400 && rpm <= 4500) { cell.className += ' sweet'; }
        text = rpm >= 10000 ? (rpm / 1000).toFixed(1) + 'k' : String(rpm);
      }
      cell.appendChild(el('div', 'r', text));
      row.appendChild(cell);
    }
    wrap.appendChild(row);
    return wrap;
  }

  // -------------------------------------------------------------------- screens

  var OFF = 'waiting';

  var SCREENS = [
    {
      id: 'overview', rail: 'Overview', title: 'Overview', eyebrow: 'Telemetry',
      accent: 'accent',
      build: function (o, narrow, opts) {
        var p = panel('Overview', 'TELEMETRY', 'accent');
        // Mirrors OverviewScreen's Follow-scheme mode: routine values alternate the
        // two scheme seeds; warnings/cautions keep their ok/caution/fault classes.
        var follow = !!(opts && opts.follow);
        p.body.appendChild(tileRow([
          tile('SPEED', o ? OFF : '38', o ? 'mph' : 'mph', o ? 'dim' : (follow ? 'accent' : null)),
          tile('RPM', o ? OFF : '3120', '', o ? 'dim' : (follow ? 'primary' : null)),
          tile('GEAR', o ? OFF : '4', o ? '' : 'est', o ? 'dim' : (follow ? 'accent' : null)),
          tile('COOLANT', o ? OFF : '188', o ? '\u00b0F' : '\u00b0F', o ? 'dim' : (follow ? 'primary' : null))
        ], !narrow));
        p.body.appendChild(tileRow([
          tile('FUEL', o ? OFF : '62', o ? '%' : '%', o ? 'dim' : (follow ? 'primary' : null)),
          tile('RANGE', o ? OFF : '218', o ? 'mi' : 'mi', o ? 'dim' : (follow ? 'accent' : null)),
          tile('BATTERY', o ? OFF : '14.2', o ? 'V' : 'V', o ? 'dim' : (follow ? 'primary' : null)),
          tile('AVG', o ? OFF : '27.4', o ? 'mpg' : 'mpg', o ? 'dim' : (follow ? 'accent' : null))
        ], !narrow));
        var fuel = el('div', 'bars-strip');
        fuel.appendChild(barBlock('Fuel level', o ? 0 : 62, o ? '\u2013' : '62%'));
        p.body.appendChild(fuel);
        p.body.appendChild(gearLadder(o, follow));
        return p;
      }
    },
    {
      id: 'rpm', rail: 'RPM', title: 'RPM / Speed', eyebrow: 'Tachometer',
      accent: 'accent',
      build: function (o) {
        var p = panel('RPM / Speed', 'TACHOMETER', 'accent');
        var r = el('div', 'row fill rpm-layout');
        // Mirrors RpmScreen: the dial and both pedal bars share the left column on the car
        // canvas; on a phone the CSS stacks the dial hero, a 2x2 readout grid and the pedals.
        var left = el('div', 'gauge-column');
        left.appendChild(gaugeWrap(gaugeSvg(o ? 0 : 3120, 6500, 7200, 8000)));
        var bars = el('div', 'row pedal-bars');
        bars.appendChild(barBlock('Throttle', o ? 0 : 24, o ? '\u2013' : '24%'));
        bars.appendChild(barBlock('Brake', 0, '0%'));
        left.appendChild(bars);
        r.appendChild(left);
        r.appendChild(statColumn([
          ['SPEED', o ? OFF : '38', 'mph', o ? 'dim' : null],
          ['GEAR', o ? OFF : '4', 'est', o ? 'dim' : null],
          ['SHIFT AT', '6500', 'rpm', 'dim'],
          ['REDLINE', '7200', 'rpm', 'dim']
        ]));
        p.body.appendChild(r);
        return p;
      }
    },
    {
      id: 'tpms', rail: 'TPMS', title: 'Tire Pressure', eyebrow: 'Wheels',
      accent: 'accent',
      build: function (o) {
        var p = panel('Tire Pressure', o ? 'TPMS \u00b7 NO DATA' : 'TPMS \u00b7 LINKED', 'accent');
        p.body.appendChild(tileRow([
          tile('FRONT LEFT', o ? OFF : '31.5', 'psi', o ? 'dim' : 'ok'),
          tile('FRONT RIGHT', o ? OFF : '31.0', 'psi', o ? 'dim' : 'ok')
        ], true));
        p.body.appendChild(tileRow([
          tile('REAR LEFT', o ? OFF : '30.5', 'psi', o ? 'dim' : 'ok'),
          tile('REAR RIGHT', o ? OFF : '29.0', 'psi', o ? 'dim' : 'caution')
        ], true));
        p.body.appendChild(tileRow([
          tile('FL TEMP', o ? OFF : '96', '\u00b0F', o ? 'dim' : null),
          tile('FR TEMP', o ? OFF : '95', '\u00b0F', o ? 'dim' : null)
        ], true));
        p.body.appendChild(tileRow([
          tile('RL TEMP', o ? OFF : '92', '\u00b0F', o ? 'dim' : null),
          tile('RR TEMP', o ? OFF : '98', '\u00b0F', o ? 'dim' : null)
        ], true));
        return p;
      }
    },
    {
      id: 'engine', rail: 'Engine', title: 'Engine', eyebrow: 'Powertrain',
      accent: 'primary',
      build: function (o) {
        var p = panel('Engine', 'POWERTRAIN', 'primary');
        p.body.appendChild(tileRow([
          tile('COOLANT', o ? OFF : '188', '\u00b0F', o ? 'dim' : 'ok'),
          tile('INTAKE', o ? OFF : '97', '\u00b0F', o ? 'dim' : null),
          tile('AMBIENT', o ? OFF : '61', '\u00b0F', o ? 'dim' : null),
          statusTile('OIL', o ? OFF : 'OK', o ? 'dim' : 'ok')
        ], true));
        p.body.appendChild(tileRow([
          tile('MAF', o ? OFF : '12.4', 'g/s', o ? 'dim' : null),
          tile('FUEL', o ? OFF : '62', '%', o ? 'dim' : null),
          tile('BATTERY', o ? OFF : '14.21', 'V', o ? 'dim' : null),
          tile('INSTANT', o ? OFF : '31.2', 'mpg', o ? 'dim' : null)
        ], true));
        p.body.appendChild(barBlock('Coolant', o ? 0 : 64, o ? '\u2013' : '188\u00b0F'));
        p.body.appendChild(barBlock('Intake', o ? 0 : 36, o ? '\u2013' : '97\u00b0F'));
        p.body.appendChild(barBlock('Fuel', o ? 0 : 62, o ? '\u2013' : '62%'));
        return p;
      }
    },
    {
      id: 'gforce', rail: 'G-Force', title: 'G-Force', eyebrow: 'Dynamics',
      accent: 'primary',
      build: function (o) {
        var p = panel('G-Force', 'DYNAMICS', 'primary');
        var r = el('div', 'row fill gforce-layout');
        // Mirrors GForceScreen: the scatter, cornering bar and zero button share the left
        // column on the car canvas; on a phone they become stacked glass cards.
        var left = el('div', 'gauge-column');
        left.appendChild(gaugeWrap(gforceSvg(o ? 0 : 0.42, o ? 0 : -0.18, 0.62)));
        left.appendChild(barBlock('Cornering load', o ? 0 : 38, o ? '\u2013' : '0.46 g'));
        var action = el('div', 'row action-row');
        action.appendChild(el('div', 'chip-button grow', 'Zero g-force'));
        left.appendChild(action);
        r.appendChild(left);
        r.appendChild(statColumn([
          ['NOW', o ? OFF : '0.46', 'g', o ? 'dim' : null],
          ['PEAK TOTAL', o ? OFF : '0.62', 'g', o ? 'dim' : 'caution'],
          ['PEAK LATERAL', o ? OFF : '0.42', 'g', o ? 'dim' : null],
          ['PEAK LONG', o ? OFF : '0.46', 'g', o ? 'dim' : null]
        ]));
        p.body.appendChild(r);
        return p;
      }
    },
    {
      id: 'diag', rail: 'Diag', title: 'Diagnostics', eyebrow: 'Faults',
      accent: 'good',
      build: function (o) {
        var lamps = [
          ['CHECK ENGINE', false], ['ABS', false], ['OIL', false],
          ['BATTERY', false], ['BRAKE', false], ['AIRBAG', false],
          ['DOOR', false], ['SEATBELT', false], ['TRACTION', false]
        ];
        var p = panel('Diagnostics', 'FAULTS \u00b7 ALL CLEAR', 'good');
        for (var i = 0; i < 9; i += 3) {
          p.body.appendChild(tileRow([
            lampTile(lamps[i][0], lamps[i][1]),
            lampTile(lamps[i + 1][0], lamps[i + 1][1]),
            lampTile(lamps[i + 2][0], lamps[i + 2][1])
          ], true));
        }
        var head = el('div', 'bar-head');
        head.appendChild(el('span', null, 'Stored codes'));
        var v = el('span', 'val ok', '0 codes');
        v.style.color = 'var(--good)';
        head.appendChild(v);
        p.body.appendChild(head);
        p.body.appendChild(el('div', 'hint', 'None reported'));
        return p;
      }
    },
    {
      id: 'system', rail: 'System', title: 'System', eyebrow: 'Link',
      accent: 'accent',
      build: function (o) {
        var p = panel('System', 'LINK', 'accent', true);
        p.body.appendChild(tileRow([
          statusTile('PI LINK', o ? 'SET UP' : 'UP', o ? 'caution' : 'ok'),
          statusTile('CAN BUS', o ? 'DOWN' : 'UP', o ? 'fault' : 'ok'),
          statusTile('TPMS', o ? 'DOWN' : 'UP', o ? 'fault' : 'ok')
        ]));
        p.body.appendChild(tileRow([
          statusTile('PI SCREEN', o ? OFF : '#3', o ? 'dim' : null),
          statusTile('DEMO MODE', 'OFF', 'dim'),
          tile('MEMORY', '38', 'MB', null)
        ]));
        p.body.appendChild(sectionLabel('PI DISPLAY'));
        var ctrl = el('div', 'row');
        ctrl.appendChild(el('div', 'chip-button', '\u2191'));
        ctrl.appendChild(el('div', 'center-note', o ? "Stepping the Pi's own screen"
          : 'Pi is showing System'));
        ctrl.appendChild(el('div', 'chip-button', '\u2193'));
        p.body.appendChild(ctrl);
        p.body.appendChild(sectionLabel('ACTIONS'));
        var actions = el('div', 'row');
        actions.appendChild(el('div', 'chip-button grow', 'Zero g-force'));
        actions.appendChild(el('div', 'chip-button grow', 'Wake display'));
        p.body.appendChild(actions);
        p.body.appendChild(sectionLabel('CONNECTION'));
        p.body.appendChild(el('div', 'field', '192.168.42.100:5000'));
        p.body.appendChild(el('div', 'field dim', "Token, from the Pi's console"));
        var applyRow = el('div', 'row');
        applyRow.appendChild(el('div', 'chip-button grow', 'Connect'));
        p.body.appendChild(applyRow);
        p.body.appendChild(sectionLabel('TRANSPORT'));
        ['USB tether: available', 'Bluetooth SPP: no paired device',
         'Bluetooth LE: no paired device'].forEach(function (line) {
          p.body.appendChild(el('div', 'hint', line));
        });
        var reconnectRow = el('div', 'row');
        reconnectRow.appendChild(el('div', 'chip-button grow', 'Reconnect'));
        p.body.appendChild(reconnectRow);
        return p;
      }
    },
    {
      id: 'roof', rail: 'Roof', title: 'Roof', eyebrow: 'RCNC-2',
      accent: 'primary',
      build: function (o) {
        var p = panel('Roof Controller', 'RCNC-2', 'primary', true);
        p.body.appendChild(tileRow([
          statusTile('FIRMWARE', o ? OFF : '44', o ? 'dim' : null),
          statusTile('PORT', o ? OFF : 'ttyACM0', o ? 'dim' : null),
          statusTile('STATE', o ? OFF : 'LINKED', o ? 'dim' : 'ok')
        ]));
        p.body.appendChild(sliderBlock('Speed limit', 30, 0, 30, 'accent'));
        p.body.appendChild(sectionLabel('MODE'));
        p.body.appendChild(chips(['One Touch', 'OEM', 'Valet'], 0));
        p.body.appendChild(pillRow('Auto, lower when the latch is released', true));
        p.body.appendChild(el('div', 'hint', 'One Touch for normal use. OEM restores the '
          + 'factory limits. Valet disables the roof.'));
        // The claim toggle mirrors the app's Roof screen: the label names the change it
        // performs, not the state it is in.
        p.body.appendChild(el('div', 'link-button',
          o ? 'Claim controller' : 'Hand back to car'));
        return p;
      }
    },
    {
      id: 'settings', rail: 'Setup', title: 'Settings', eyebrow: 'Configuration',
      accent: 'accent',
      build: function (o, narrow, opts) {
        var p = panel('Settings', 'CONFIGURATION', 'accent', true);
        // Mirrors the car layout: two natural-height columns inside the scrolling body,
        // stacked into one column on a phone (LedScreen/SettingsScreen isNarrow branch).
        var cols = el('div', 'row stack-on-phone');
        cols.style.alignItems = 'flex-start';

        var left = el('div');
        left.style.cssText = 'flex:1 1 0; display:flex; flex-direction:column; min-width:0;';
        left.appendChild(sectionLabel('COLOR SCHEME'));
        left.appendChild(schemeGrid(opts));
        left.appendChild(sectionLabel('OVERVIEW PAGE'));
        left.appendChild(chips(['Default', 'Follow scheme'], opts.follow ? 1 : 0));
        left.appendChild(sectionLabel('DISPLAY AND SOUND'));
        left.appendChild(sliderBlock('Brightness', 80, 10, 100, 'accent'));
        left.appendChild(sliderBlock('Volume', 70, 0, 100, 'accent'));
        left.appendChild(pillRow('Speed in mph', true));
        left.appendChild(pillRow('Demo mode', false));
        left.appendChild(sectionLabel('SHIFT LIGHT'));
        left.appendChild(sliderBlock('Shift at', 6500, 4000, 7500, 'primary'));
        left.appendChild(sliderBlock('Redline', 7200, 5000, 8000, 'primary'));

        var right = el('div');
        right.style.cssText = 'flex:1 1 0; display:flex; flex-direction:column; min-width:0;';
        right.appendChild(sectionLabel('TIRE PRESSURE'));
        right.appendChild(sliderBlock('Low warning', 28, 15, 40, 'warn'));
        right.appendChild(sliderBlock('High warning', 36, 25, 55, 'warn'));
        right.appendChild(sectionLabel('ENGINE WARNING'));
        right.appendChild(sliderBlock('Coolant warn', 220, 180, 260, 'bad'));
        right.appendChild(sectionLabel('LED STRIP'));
        var ledLink = el('div', 'led-link', 'LED strip: Center out \u00b7 on \u203a');
        ledLink.dataset.goto = 'led';
        right.appendChild(ledLink);
        right.appendChild(sectionLabel('CLUTCH DISPLAY'));
        right.appendChild(chips(['Gear', 'C for clutch', 'S for shifting', 'Dash'], 0));
        right.appendChild(sectionLabel('TRIP COMPUTER'));
        var tripRow = el('div', 'row');
        tripRow.appendChild(el('div', 'chip-button grow', 'Clear MPG and range totals'));
        right.appendChild(tripRow);

        cols.appendChild(left);
        cols.appendChild(right);
        p.body.appendChild(cols);
        return p;
      }
    },
    {
      id: 'led', rail: 'LED', title: 'LED Strip', eyebrow: 'Lighting',
      accent: 'primary',
      build: function (o) {
        var p = panel('LED Strip', 'LIGHTING', 'primary', true);
        var cols = el('div', 'row stack-on-phone');
        cols.style.alignItems = 'flex-start';

        var left = el('div');
        left.style.cssText = 'flex:1 1 0; display:flex; flex-direction:column; min-width:0;';
        left.appendChild(sectionLabel('STRIP'));
        left.appendChild(pillRow('Strip on', !o));
        left.appendChild(sliderBlock('Brightness', 255, 0, 255, 'accent'));
        left.appendChild(chips(['Center out', 'Left to right', 'Right to left', 'Center in'], 0));
        left.appendChild(chips(['Gradient', 'Wash'], 0));
        left.appendChild(sectionLabel('COLOR RAMP'));
        left.appendChild(pillRow('Follow theme', true));
        left.appendChild(sliderBlock('Start RPM', 0, 0, 7900, 'accent'));
        left.appendChild(sliderBlock('Full at', 6800, 2000, 8000, 'primary'));
        var stopLabels = ['S1 · start', 'S2 · 21%', 'S3 · 41%', 'S4 · 66%', 'S5 · 85%', 'S6 · full'];
        var stopColours = ['0000ff', '00dcff', '00d700', 'ffd500', 'ff8000', 'ff0000'];
        stopLabels.forEach(function (label, i) {
          left.appendChild(colorRow(label, stopColours[i]));
        });

        var right = el('div');
        right.style.cssText = 'flex:1 1 0; display:flex; flex-direction:column; min-width:0;';
        right.appendChild(sectionLabel('SHIFT LIGHT'));
        right.appendChild(pillRow('Flash on shift', true));
        right.appendChild(sliderBlock('Start at', 6300, 2000, 8000, 'bad'));
        right.appendChild(sliderBlock('Flash rate', 8, 2, 15, 'bad'));
        right.appendChild(colorRow('Color', 'ff0000'));
        right.appendChild(sectionLabel('DIAGNOSTICS'));
        var line = el('div', 'diag-line', o ? 'Strip: not answering' : 'Strip: OK');
        line.style.color = o ? 'var(--bad)' : 'var(--good)';
        right.appendChild(line);
        right.appendChild(el('div', 'hint', o
          ? 'No status from the Nano'
          : '30 fps \u00b7 last -- \u00b7 full 6800 rpm \u00b7 8 Hz'));
        var actions = el('div', 'row');
        var selfTest = el('div', 'chip-button grow', 'Self test');
        selfTest.dataset.toast = 'Self test sent';
        var identify = el('div', 'chip-button grow', 'Identify');
        identify.dataset.toast = 'Identify sent';
        actions.appendChild(selfTest);
        actions.appendChild(identify);
        right.appendChild(actions);

        cols.appendChild(left);
        cols.appendChild(right);
        p.body.appendChild(cols);
        return p;
      }
    }
  ];

  function lampTile(name, bad) {
    var t = el('div', 'tile lamp' + (bad ? ' bad' : ''));
    var dot = el('div', 'dot');
    t.appendChild(dot);
    var texts = el('div', 'lamp-text');
    texts.appendChild(el('div', 'lamp-name', name));
    texts.appendChild(el('div', 'lamp-state ' + (bad ? 'fault' : 'ok'), bad ? 'ON' : 'OK'));
    t.appendChild(texts);
    return t;
  }

  // ---------------------------------------------------------------------- shell

  /** The drawer's groups, by screen index. Mirrors MainActivity.DRAWER_GROUPS. */
  var DRAWER_GROUPS = [
    { name: 'Live', items: [0, 1, 2, 3, 4] },
    { name: 'Status', items: [5, 6] },
    { name: 'Control', items: [7, 8, 9] }
  ];

  /**
   * Battery and clock, in the corner a system bar would have used.
   *
   * The battery is DOM rather than a glyph for the same reason BatteryIcon.java draws it: a
   * font that lacks the character is worse than no readout at all. The geometry matches the
   * Java one, including the bolt's clip-path, which is the same seven normalized points.
   */
  function buildStatusChip(opts) {
    var chip = el('div', 'status-chip');
    var level = opts.battery;

    var bat = el('div', 'battery'
      + (opts.charging ? ' charging' : (level <= 15 ? ' low' : '')));
    bat.appendChild(el('div', 'battery-body'));
    bat.appendChild(el('div', 'battery-nub'));
    var inner = el('div', 'battery-inner');
    if (level > 0) {
      var fill = el('div', 'battery-fill');
      fill.style.width = level + '%';
      inner.appendChild(fill);
    }
    bat.appendChild(inner);
    if (opts.charging) {
      bat.appendChild(el('div', 'battery-bolt'));
    }

    chip.appendChild(bat);
    chip.appendChild(el('div', 'battery-pct', level + '%'));
    chip.appendChild(el('div', 'clock', opts.clock));
    return chip;
  }

  /**
   * The phone's drawer, mirroring MainActivity.buildDrawer.
   *
   * Rendered only on request (?drawer=1). It overlays the whole shell, so it is only useful as
   * its own picture and never as a contact-sheet cell.
   */
  function buildDrawer(opts, p) {
    var host = el('div', 'drawer-host');
    var scrim = el('div', 'drawer-scrim');
    scrim.dataset.action = 'close-drawer';
    host.appendChild(scrim);
    var panel = el('div', 'drawer-panel');

    DRAWER_GROUPS.forEach(function (g) {
      panel.appendChild(el('div', 'drawer-group', g.name));
      g.items.forEach(function (i) {
        var row = el('div',
          'drawer-row' + (i === opts.screenIndex ? ' on' : ''), SCREENS[i].title);
        row.dataset.index = i;
        panel.appendChild(row);
      });
    });

    panel.appendChild(el('div', 'drawer-group', 'Display'));
    var schemeRow = el('div', 'drawer-row action', 'Scheme: ' + p.name + ' \u203a');
    schemeRow.dataset.goto = 'settings';
    panel.appendChild(schemeRow);
    var themeRow = el('div', 'drawer-row action',
      'Theme: ' + (opts.mode === 'dark' ? 'dark' : 'light'));
    themeRow.dataset.action = 'theme';
    panel.appendChild(themeRow);
    var edgeRow = el('div', 'drawer-row action', 'Edge: ' + opts.edge + ' dp');
    edgeRow.dataset.action = 'edge';
    panel.appendChild(edgeRow);
    panel.appendChild(el('div', 'drawer-group', 'App'));
    var exitRow = el('div', 'drawer-row action danger', 'Exit');
    exitRow.dataset.action = 'close-drawer';
    panel.appendChild(exitRow);

    host.appendChild(panel);
    return host;
  }

  function buildDevice(opts) {
    var device = el('div', 'device');
    var p = palette(opts.scheme, opts.mode === 'dark', opts.customA, opts.customB);
    var narrow = opts.narrow;
    applyTheme(device, p, narrow);

    device.style.flexDirection = 'column';
    if (narrow) {
      // A phone is not a car canvas. See the .device.phone rule.
      device.className = 'device phone';
    }
    // The car's edge inset, mirroring MainActivity.edgeInset(): the phone has none.
    device.style.setProperty('--edge-left', (narrow ? 0 : opts.edge) + 'px');
    if (opts.canvas && !narrow) {
      device.style.width = opts.canvas[0] + 'px';
      device.style.height = opts.canvas[1] + 'px';
    }

    // The head unit's own button bar, over the top of everything the app draws.
    if (opts.headunit && !narrow) {
      device.style.setProperty('--headunit-bar', opts.headunitBar + 'px');
    }

    // The animated editorial ground, behind the shell and panes.
    var ambient = el('div', 'ambient');
    for (var ob = 0; ob < 3; ob++) { ambient.appendChild(el('div', 'orb orb' + (ob + 1))); }
    device.appendChild(ambient);

    // title row: brand eyebrow, the screen as a display title with its accent rule,
    // then the link state and the shell controls. Mirrors MainActivity.buildTopBar().
    var titleRow = el('div', 'title-row');
    var current = SCREENS[opts.screenIndex];
    var titleStack = el('div', 'title-stack');
    titleStack.appendChild(el('div', 'title-eyebrow', 'MX5 TELEMETRY'));
    titleStack.appendChild(el('div', 'title-text', current.title));
    titleStack.appendChild(el('div', 'title-rule'));
    titleRow.appendChild(titleStack);
    var pill = el('div', 'pill ' + (opts.offline ? 'off' : 'on'), opts.offline ? 'OFFLINE' : 'LINKED');
    titleRow.appendChild(pill);
    if (narrow) {
      // One line, like the Java: the title, the link state, and the way in. Scheme, theme,
      // battery and clock all live in the drawer or on the OS status bar.
      var ham = el('div', 'hamburger');
      ham.dataset.action = 'drawer';
      for (var hb = 0; hb < 3; hb++) {
        ham.appendChild(el('span'));
      }
      titleRow.appendChild(ham);
    } else {
      titleRow.appendChild(buildStatusChip(opts));
      var schemeChip = el('div', 'chip-button', 'Scheme \u203a');
      schemeChip.dataset.goto = 'settings';
      titleRow.appendChild(schemeChip);
      var themeChip = el('div', 'chip-button', opts.mode === 'dark' ? 'Dark' : 'Light');
      themeChip.dataset.action = 'theme';
      titleRow.appendChild(themeChip);
      // Mirrors MainActivity's EDGE chip: the head unit's own bar can be over the left of
      // the projection, and this is what moves the shell clear of it.
      var edgeChip = el('div', 'chip-button', 'Edge ' + opts.edge);
      edgeChip.dataset.action = 'edge';
      titleRow.appendChild(edgeChip);
      var exitBtn = el('div', 'exit-button', 'Exit');
      exitBtn.dataset.action = 'close-drawer';
      titleRow.appendChild(exitBtn);
    }
    device.appendChild(titleRow);

    // body: a left rail on the car. Nothing on a phone: the drawer carries navigation there,
    // so there is no strip of chips under the title any more.
    var body = el('div', 'body');
    if (!narrow) {
      var rail = el('div', 'rail');
      SCREENS.forEach(function (s, i) {
        var item = el('div', 'rail-item' + (i === opts.screenIndex ? ' on' : ''));
        item.dataset.index = i;
        item.appendChild(el('div', 'marker'));
        item.appendChild(el('span', null, s.rail));
        rail.appendChild(item);
      });
      body.appendChild(rail);
    }

    var content = el('div', 'content');
    content.appendChild(current.build(opts.offline, narrow, opts));
    body.appendChild(content);
    device.appendChild(body);

    // footer
    var footer = el('div', 'footer');
    footer.appendChild(el('div', 'footer-hairline'));
    var frow = el('div', 'footer-row');
    frow.appendChild(el('span', null, opts.narrow ? 'BLUETOOTH SPP'
      : (opts.offline ? 'No Pi set up, see System' : 'http://192.168.42.100:5000')));
    var state = opts.offline ? 'OFFLINE' : 'LIVE';
    frow.appendChild(el('span', 'right', state + '  \u00b7  ' + (opts.offline ? 0 : 3120) + ' rpm'));
    footer.appendChild(frow);
    device.appendChild(footer);

    if (narrow && opts.drawer) {
      device.appendChild(buildDrawer(opts, p));
    }

    if (opts.headunit && !narrow) {
      device.appendChild(buildHeadUnitBar());
    }
    return device;
  }

  /**
   * The head unit's button bar.
   *
   * A black strip of virtual buttons over the left edge, which is what the Pioneer AVH
   * draws on top of the projection. Included so the mimic can answer the only question that
   * matters about a layout: does the bar eat anything the driver needs?
   */
  function buildHeadUnitBar() {
    var bar = el('div', 'headunit-bar');
    ['\u2302', '\u266B', '\u25C0', '\u25B6', '\u2699'].forEach(function (glyph) {
      bar.appendChild(el('div', 'headunit-key', glyph));
    });
    return bar;
  }

  /**
   * Put the mimic on the page: one screen, or all nine at half scale.
   *
   * The contact sheet exists because judging one screen at a time hides the thing that
   * actually matters for consistency, which is whether the nine look like one app.
   */
  var currentOpts = null;

  function present(opts) {
    currentOpts = opts;
    document.body.innerHTML = '';

    if (opts.all) {
      var sheet = el('div', 'sheet');
      SCREENS.forEach(function (s, i) {
        var cell = el('div', 'sheet-cell');
        cell.appendChild(el('div', 'sheet-label', s.title));
        var frame = el('div', 'sheet-frame');
        frame.appendChild(buildDevice({
          screenIndex: i,
          scheme: opts.scheme,
          mode: opts.mode,
          narrow: false,
          offline: opts.offline,
          edge: opts.edge,
          canvas: opts.canvas,
          headunit: opts.headunit,
          headunitBar: opts.headunitBar
        }));
        cell.appendChild(frame);
        sheet.appendChild(cell);
      });
      document.body.appendChild(sheet);
      return;
    }

    var device = buildDevice(opts);
    document.body.appendChild(device);
    wireDevice(device, opts);
  }

  function renderWith(changes) {
    Object.assign(currentOpts, changes);
    syncUrl(currentOpts);
    present(currentOpts);
  }

  function navigateTo(index) {
    if (index < 0 || index >= SCREENS.length) { return; }
    renderWith({ screenIndex: index, drawer: false });
  }

  function syncUrl(opts) {
    if (!window.history || !window.history.replaceState || opts.all) { return; }
    var q = new URLSearchParams();
    if (opts.screenIndex !== 0) { q.set('screen', SCREENS[opts.screenIndex].id); }
    if (opts.scheme !== 'aurora') { q.set('scheme', opts.scheme); }
    if (opts.scheme === 'custom') { q.set('a', opts.customA); q.set('b', opts.customB); }
    if (opts.follow) { q.set('follow', '1'); }
    if (opts.mode === 'light') { q.set('mode', 'light'); }
    if (opts.offline) { q.set('offline', '1'); }
    if (opts.drawer) { q.set('drawer', '1'); }
    if (opts.edge !== 64) { q.set('edge', String(opts.edge)); }
    var query = q.toString();
    window.history.replaceState({}, '', location.pathname + (query ? '?' + query : ''));
  }

  function wireDevice(device, opts) {
    device.addEventListener('click', function (e) {
      var t = e.target;
      var actionEl = t.closest('[data-action]');
      if (actionEl) {
        var action = actionEl.dataset.action;
        if (action === 'drawer') { renderWith({ drawer: !opts.drawer }); return; }
        if (action === 'close-drawer') { renderWith({ drawer: false }); return; }
        if (action === 'scheme') {
          var idx = 0;
          T.schemes.forEach(function (s, i) { if (s.id === opts.scheme) { idx = i; } });
          // Like MainActivity.rebuildUi(): the drawer closes as the shell rebuilds.
          renderWith({ scheme: T.schemes[(idx + 1) % T.schemes.length].id, drawer: false });
          return;
        }
        if (action === 'theme') {
          renderWith({ mode: opts.mode === 'dark' ? 'light' : 'dark', drawer: false });
          return;
        }
        if (action === 'edge') {
          var presets = [0, 40, 64, 88, 112, 144];
          var ei = presets.indexOf(opts.edge);
          renderWith({ edge: presets[(ei + 1) % presets.length], drawer: false });
          return;
        }
      }

      var schemeEl = t.closest('[data-scheme]');
      if (schemeEl) {
        renderWith({ scheme: schemeEl.dataset.scheme, drawer: false });
        return;
      }

      var gotoEl = t.closest('[data-goto]');
      if (gotoEl) {
        var targetId = gotoEl.dataset.goto;
        for (var gi = 0; gi < SCREENS.length; gi++) {
          if (SCREENS[gi].id === targetId) { navigateTo(gi); return; }
        }
        return;
      }

      var indexEl = t.closest('[data-index]');
      if (indexEl) { navigateTo(Number(indexEl.dataset.index)); return; }

      var toastEl = t.closest('[data-toast]');
      if (toastEl) { showToast(toastEl.dataset.toast); return; }

      var sw = t.closest('.switch');
      if (sw && sw.closest('.pill-row')) {
        var on = !sw.classList.contains('on');
        sw.classList.toggle('on', on);
        sw.classList.toggle('off', !on);
        sw.textContent = on ? 'ON' : 'OFF';
        return;
      }

      var chip = t.closest('.chips .chip');
      if (chip) {
        Array.prototype.forEach.call(chip.parentNode.children, function (c) {
          c.classList.remove('on');
        });
        chip.classList.add('on');
        return;
      }

      var swatch = t.closest('.swatch');
      if (swatch) {
        Array.prototype.forEach.call(swatch.parentNode.children, function (s) {
          s.classList.remove('on');
        });
        swatch.classList.add('on');
        return;
      }

      var track = t.closest('.slider-track');
      if (track) {
        var block = track.closest('.slider-block');
        if (block) {
          var rect = track.getBoundingClientRect();
          var frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
          var min = Number(block.dataset.min);
          var max = Number(block.dataset.max);
          var value = Math.round(min + (max - min) * frac);
          block.dataset.value = String(value);
          var val = block.querySelector('.val');
          if (val) { val.textContent = String(value); }
          var knob = block.querySelector('.slider-knob');
          if (knob) { knob.style.left = (frac * 100) + '%'; }
        }
      }
    });
  }

  var toastTimer = null;
  function showToast(message) {
    var old = document.querySelector('.mimic-toast');
    if (old) { old.remove(); }
    var root = document.querySelector('.device');
    if (!root) { return; }
    var toast = el('div', 'mimic-toast', message);
    root.appendChild(toast);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { if (toast.parentNode) { toast.remove(); } }, 1800);
  }

  // ----------------------------------------------------------------------- boot

  function params() {
    var q = new URLSearchParams(location.search);
    var id = q.get('screen') || 'overview';
    var idx = 0;
    SCREENS.forEach(function (s, i) { if (s.id === id || s.rail.toLowerCase() === id.toLowerCase()) { idx = i; } });
    var bat = parseInt(q.get('battery'), 10);
    var edge = parseInt(q.get('edge'), 10);
    var canvas = (q.get('canvas') || '').split('x');
    var bar = parseInt(q.get('bar'), 10);
    var narrowParam = q.get('narrow');
    var phoneViewport = window.innerWidth < 700;
    var narrow = narrowParam === '1' || (narrowParam !== '0' && phoneViewport);
    // Phone/device-emulation dimensions always get the phone shell, even if an old
    // ?all=1 contact-sheet URL is still open. Selecting phone dimensions in Edge
    // DevTools is the signal to show the app as it appears on a phone.
    var all = q.get('all') === '1' && !narrow;
    return {
      screenIndex: idx,
      scheme: q.get('scheme') || 'aurora',
      // Custom scheme seeds (?scheme=custom&a=ff0000&b=ff0000) and the Overview's
      // "Follow scheme" setting (?follow=1), mirroring Palette custom + the setting.
      customA: normHex(q.get('a'), '00c1c1'),
      customB: normHex(q.get('b'), 'ff379b'),
      follow: q.get('follow') === '1',
      mode: q.get('mode') === 'light' ? 'light' : 'dark',
      narrow: narrow,
      offline: q.get('offline') === '1',
      all: all,
      drawer: q.get('drawer') === '1',
      // Mirrors MainActivity.EDGE_LEFT_CAR_DP. ?edge=0 shows what the car looked like
      // before the inset existed.
      edge: isNaN(edge) ? 64 : edge,
      // ?canvas=800x480 gets the old, too-tall canvas back for a side-by-side.
      canvas: canvas.length === 2 && parseInt(canvas[0], 10) > 0
        ? [parseInt(canvas[0], 10), parseInt(canvas[1], 10)] : null,
      headunit: q.get('headunit') === '1',
      headunitBar: isNaN(bar) ? 80 : bar,
      // Both are overridable so a screenshot is reproducible. A real clock in a screenshot
      // makes two runs differ for no reason, which is how a real regression gets missed.
      battery: isNaN(bat) ? 72 : bat,
      charging: q.get('charging') === '1',
      clock: q.get('clock') || clockNow()
    };
  }

  function clockNow() {
    var d = new Date();
    return ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
  }

  window.MX5_MIMIC = {
    build: buildDevice,
    present: present,
    screens: SCREENS,
    palette: palette,
    params: params
  };

  // Edge/Chrome DevTools "dimensions: phone" resizes the viewport without reloading.
  // Re-evaluate the shell as the viewport changes: wide -> car layout, narrow -> the
  // phone app shell with its drawer. An explicit ?narrow=0/1 sticks.
  var resizeTimer = null;
  window.addEventListener('resize', function () {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(function () {
      if (!currentOpts) { return; }
      var q = new URLSearchParams(location.search);
      var explicit = q.get('narrow');
      if (explicit === '0') { return; }
      var phone = explicit === '1' || window.innerWidth < 700;
      if (currentOpts.all && phone) {
        present(params());
      } else if (currentOpts.narrow !== phone) {
        var next = Object.assign({}, currentOpts, { narrow: phone, all: false, drawer: false });
        syncUrl(next);
        present(next);
      }
    }, 120);
  });

  present(params());
})();
