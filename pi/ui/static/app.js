// MX5 Remote - client.
// This is a service page, so motion here means "state changed" and nothing else.
// The theme class is painted before first frame by the inline script in
// index.html; initTheme() below is the authority and owns the repaint.

const PARAMS = new URLSearchParams(window.location.search);
const URL_TOKEN = PARAMS.get('token');
const TOKEN = URL_TOKEN || localStorage.getItem('mx5_token') || '';
if (TOKEN) {
    localStorage.setItem('mx5_token', TOKEN);
}
// The token is persisted above; keep it out of the address bar so it does not
// stay in browser history or get copied with the URL.
if (URL_TOKEN !== null && window.history && window.history.replaceState) {
    PARAMS.delete('token');
    const query = PARAMS.toString();
    window.history.replaceState({}, document.title,
        window.location.pathname + (query ? '?' + query : '') + window.location.hash);
}

const AUTH_HEADERS = {
    'Content-Type': 'application/json',
    'Authorization': 'Bearer ' + TOKEN
};

const SCREENS = ['Overview', 'RPM', 'TPMS', 'Engine', 'G-Force', 'Diagnostics', 'System', 'Settings'];

let socket = null;
let currentScreen = 0;
let latestTelemetry = null;
let currentSettings = {};
let roofEditing = false;
let roofSpeedTimer = null;

/* ------------------------------------------------------------------ theme */

function applyTheme(mode) {
    document.body.classList.toggle('light-theme', mode === 'light');
    document.body.classList.toggle('dark-theme', mode !== 'light');
    const btn = document.getElementById('btn-theme');
    if (btn) {
        btn.textContent = mode === 'light' ? 'Dark' : 'Light';
    }
    try {
        localStorage.setItem('mx5_theme', mode);
    } catch (e) {
        /* private mode; the choice simply will not persist */
    }
}

function initTheme() {
    let mode = null;
    try {
        mode = localStorage.getItem('mx5_theme');
    } catch (e) {
        /* ignored */
    }
    if (!mode) {
        mode = window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
    }
    applyTheme(mode);

    const btn = document.getElementById('btn-theme');
    if (btn) {
        btn.addEventListener('click', () => {
            applyTheme(document.body.classList.contains('light-theme') ? 'dark' : 'light');
        });
    }
}

/* --------------------------------------------------------------- schemes */

/* A scheme is two hues; everything else is derived from them in style.css.
   Keep this list in step with the "body[data-scheme='...']" blocks there.
   Aurora is the default pair, so it is what "nothing chosen" already looks
   like, and it is the dot that lights up on a first visit. */
const SCHEMES = [
    { id: 'aurora', name: 'Aurora', a: '#00c1c1', b: '#ff379b' },
    { id: 'crimson', name: 'Crimson', a: '#dc2626', b: '#f472b6' },
    { id: 'emerald', name: 'Emerald', a: '#10b981', b: '#06b6d4' },
    { id: 'sakura', name: 'Sakura', a: '#ec4899', b: '#a78bfa' },
    { id: 'midnight', name: 'Midnight', a: '#3b82f6', b: '#8b5cf6' },
    { id: 'sunset', name: 'Sunset', a: '#f97316', b: '#ec4899' },
    { id: 'ocean', name: 'Ocean', a: '#06b6d4', b: '#3b82f6' },
    { id: 'cyberpunk', name: 'Cyberpunk', a: '#f0e030', b: '#e040fb' },
    { id: 'monokai', name: 'Monokai', a: '#a6e22e', b: '#66d9ef' },
    { id: 'usa', name: 'USA', a: '#b22234', b: '#3c3b6e' },
    { id: 'forest', name: 'Forest', a: '#4d8c57', b: '#65a30d' },
    { id: 'neutral', name: 'Neutral', a: '#808080', b: '#808080' }
];

let currentScheme = 'aurora';

function applyScheme(id) {
    currentScheme = id;
    document.body.setAttribute('data-scheme', id);
    try {
        localStorage.setItem('mx5_scheme', id);
    } catch (e) {
        /* private mode; the choice simply will not persist */
    }
    document.querySelectorAll('.mx-swatch').forEach((b) => {
        const on = b.dataset.scheme === id;
        b.classList.toggle('is-active', on);
        b.setAttribute('aria-checked', on ? 'true' : 'false');
    });
}

function initScheme() {
    const host = document.getElementById('scheme-picker');
    if (!host) return;

    host.innerHTML = '';
    SCHEMES.forEach((s) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'mx-swatch';
        b.dataset.scheme = s.id;
        b.title = s.name;
        b.setAttribute('role', 'radio');
        b.setAttribute('aria-label', s.name);
        b.setAttribute('aria-checked', 'false');
        b.style.background = 'linear-gradient(135deg, ' + s.a + ', ' + s.b + ')';
        b.addEventListener('click', () => applyScheme(s.id));
        host.appendChild(b);
    });

    let stored = null;
    try {
        stored = localStorage.getItem('mx5_scheme');
    } catch (e) {
        /* ignored */
    }
    applyScheme(SCHEMES.some((s) => s.id === stored) ? stored : 'aurora');
}

/* --------------------------------------------------------------- sockets */

function initSocket() {
    socket = io({ auth: { token: TOKEN } });

    socket.on('connect', () => {
        setLinkState('live', 'Linked');
        socket.emit('request_status');
    });

    socket.on('disconnect', () => setLinkState('down', 'Offline'));

    socket.on('status', (data) => {
        if (data && data.settings) applySettings(data.settings);
        if (typeof data.screen === 'number') {
            updateCurrentScreen(data.screen);
        }
        if ('demo_mode' in data) {
            const t = document.getElementById('toggle-demo');
            if (t) t.checked = !!data.demo_mode;
        }
    });

    socket.on('screen_changed', (data) => {
        if (typeof data.screen === 'number') {
            updateCurrentScreen(data.screen);
        }
    });

    socket.on('setting_changed', (data) => {
        if (!data) return;
        const merged = Object.assign({}, currentSettings, data);
        if ('demo_mode' in data) merged.demo_mode = !!data.demo_mode;
        applySettings(merged);
    });

    socket.on('roof_changed', (data) => renderRoof(data));
}

function setLinkState(state, text) {
    const el = document.getElementById('link-state');
    if (!el) return;
    el.classList.toggle('is-live', state === 'live');
    el.classList.toggle('is-down', state === 'down');
    const label = document.getElementById('link-state-text');
    if (label) label.textContent = text;
}

/* ---------------------------------------------------------------- screens */

function buildScreens() {
    const list = document.getElementById('screen-list');
    if (!list) return;
    list.innerHTML = '';
    SCREENS.forEach((name, i) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'mx-chip';
        b.dataset.screen = String(i);
        b.textContent = name;
        b.addEventListener('click', () => changeScreen(i));
        list.appendChild(b);
    });
    updateCurrentScreen(0);
}

function updateCurrentScreen(screen) {
    currentScreen = screen;
    const title = document.getElementById('display-title');
    if (title) title.textContent = SCREENS[screen] || 'Unknown';
    document.querySelectorAll('#screen-list .mx-chip').forEach((b) => {
        b.classList.toggle('is-active', Number(b.dataset.screen) === screen);
    });
    renderScreen();
}

function changeScreen(screen) {
    fetch('/api/screen/' + screen, { method: 'POST', headers: AUTH_HEADERS })
        .then((r) => r.json())
        .then((d) => {
            if (d.success) {
                updateCurrentScreen(screen);
                vibrate();
            }
        })
        .catch((err) => console.error('Screen change failed:', err));
}

function stepScreen(delta) {
    const url = delta > 0 ? '/api/screen/next' : '/api/screen/prev';
    fetch(url, { method: 'POST', headers: AUTH_HEADERS })
        .then((r) => r.json())
        .then((d) => {
            if (d.success) {
                updateCurrentScreen(d.screen);
                vibrate();
            }
        })
        .catch((err) => console.error('Screen step failed:', err));
}

/* --------------------------------------------------------------- settings */

const SETTING_IDS = {
    'brightness': 'brightness',
    'volume': 'volume',
    'shift-rpm': 'shift_rpm',
    'redline-rpm': 'redline_rpm',
    'tire-psi': 'tire_low_psi',
    'tire-high-psi': 'tire_high_psi',
    'coolant-warn': 'coolant_warn',
    'led-seq': 'led_sequence',
    'clutch-mode': 'clutch_display_mode'
};

const LED_NAMES = ['', 'Center out', 'Left to right', 'Right to left', 'Center in'];
const CLUTCH_NAMES = ['Gear number, colored', 'C for clutch', 'S for shifting', 'Dash for unknown'];

const setters = {};

function initSettings() {
    document.querySelectorAll('.mx-slider:not(#roof-speed)').forEach((el) => {
        setters[el.id] = debounce((v) => postSetting(SETTING_IDS[el.id] || el.id, v), 300);
        el.addEventListener('input', () => {
            const out = document.getElementById(el.id + '-value');
            if (out) out.textContent = el.value;
            setters[el.id](el.value);
        });
    });

    ['led-seq', 'clutch-mode'].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.addEventListener('change', () => {
            const out = document.getElementById(id + '-value');
            const names = id === 'led-seq' ? LED_NAMES : CLUTCH_NAMES;
            if (out) out.textContent = names[Number(el.value)] || el.value;
            postSetting(SETTING_IDS[id], el.value);
        });
    });

    [['toggle-demo', 'demo_mode'], ['toggle-mph', 'use_mph']].forEach(([id, name]) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.addEventListener('change', () => postSetting(name, el.checked ? 1 : 0));
    });

    const cal = document.getElementById('btn-calibrate');
    if (cal) {
        cal.addEventListener('click', () => {
            fetch('/api/calibrate_imu', { method: 'POST', headers: AUTH_HEADERS })
                .then((r) => r.json())
                .then((d) => {
                    if (d.success) {
                        showToast('G-force zero set', 'success');
                        vibrate();
                    } else {
                        showToast(d.message || 'Calibration failed', 'error');
                    }
                })
                .catch(() => showToast('Calibration failed', 'error'));
        });
    }

    const resetMpg = document.getElementById('btn-reset-mpg');
    if (resetMpg) {
        // Destructive and irreversible, so it asks first - this is the lifetime
        // average and range, not a trip meter.
        resetMpg.addEventListener('click', () => {
            if (!confirm('Clear the stored MPG and range totals?')) return;
            fetch('/api/mpg/reset', { method: 'POST', headers: AUTH_HEADERS })
                .then((r) => r.json())
                .then((d) => {
                    if (d.success) {
                        showToast('Gas totals cleared', 'success');
                        vibrate();
                    } else {
                        showToast(d.message || 'Reset failed', 'error');
                    }
                })
                .catch(() => showToast('Reset failed', 'error'));
        });
    }
}

function applySettings(settings) {
    if (!settings) return;
    currentSettings = Object.assign({}, currentSettings, settings);

    const values = {
        'brightness': ['brightness', Math.round],
        'volume': ['volume', Math.round],
        'shift-rpm': ['shift_rpm', Math.round],
        'redline-rpm': ['redline_rpm', Math.round],
        'tire-psi': ['tire_low_psi', null],
        'tire-high-psi': ['tire_high_psi', null],
        'coolant-warn': ['coolant_warn_f', Math.round],
        'led-seq': ['led_sequence', Math.round],
        'clutch-mode': ['clutch_display_mode', Math.round]
    };

    Object.keys(values).forEach((id) => {
        const el = document.getElementById(id);
        const key = values[id][0];
        if (!el || !(key in currentSettings)) return;
        const round = values[id][1];
        const raw = currentSettings[key];
        el.value = round ? String(round(raw)) : String(raw);
        const out = document.getElementById(id + '-value');
        if (!out) return;
        if (id === 'led-seq') out.textContent = LED_NAMES[Number(raw)] || raw;
        else if (id === 'clutch-mode') out.textContent = CLUTCH_NAMES[Number(raw)] || raw;
        else out.textContent = el.value;
    });

    const checkboxes = [['toggle-demo', 'demo_mode'], ['toggle-mph', 'use_mph']];
    checkboxes.forEach(([id, key]) => {
        const el = document.getElementById(id);
        if (el && (key in currentSettings)) el.checked = !!currentSettings[key];
    });

    renderScreen();
}

function loadStatus() {
    fetch('/api/status', { headers: AUTH_HEADERS })
        .then((r) => r.json())
        .then((data) => {
            if (data.settings) applySettings(data.settings);
            if (typeof data.screen === 'number') updateCurrentScreen(data.screen);
        })
        .catch((err) => console.error('Status load failed:', err));
}

function loadTelemetry() {
    fetch('/api/telemetry', { headers: AUTH_HEADERS })
        .then((r) => {
            if (!r.ok) throw new Error('HTTP ' + r.status);
            return r.json();
        })
        .then((data) => {
            latestTelemetry = data;
            renderScreen();
        })
        .catch((err) => console.error('Telemetry load failed:', err));
}

function postSetting(name, value) {
    if (!name) return;
    fetch('/api/settings/update', {
        method: 'POST',
        headers: AUTH_HEADERS,
        body: JSON.stringify({ name: name, value: value })
    })
        .then((r) => r.json())
        .then((d) => {
            if (!d.success) {
                showToast(d.error || 'Setting rejected', 'error');
            }
        })
        .catch((err) => console.error('Setting update failed:', err));
}

/* ------------------------------------------------------------ roof panel */

function initRoof() {
    const slider = document.getElementById('roof-speed');
    const auto = document.getElementById('roof-auto');
    if (!slider || !auto) return;

    slider.addEventListener('input', () => {
        const out = document.getElementById('roof-speed-value');
        if (out) out.textContent = slider.value;
        roofEditing = true;
        clearTimeout(roofSpeedTimer);
        roofSpeedTimer = setTimeout(() => {
            roofEditing = false;
            postRoof('/api/roof/speed', Number(slider.value),
                'Speed limit set to ' + slider.value + ' mph');
        }, 400);
    });

    auto.addEventListener('change', () => {
        postRoof('/api/roof/auto', auto.checked ? 1 : 0,
            auto.checked ? 'Auto enabled' : 'Auto disabled');
    });

    document.querySelectorAll('#roof-modes .mx-chip').forEach((btn) => {
        btn.addEventListener('click', () => {
            postRoof('/api/roof/mode', Number(btn.dataset.mode),
                'Mode ' + btn.textContent.trim());
        });
    });

    const refresh = document.getElementById('roof-refresh');
    if (refresh) refresh.addEventListener('click', () => loadRoofStatus());

    const connect = document.getElementById('roof-connect');
    if (connect) {
        connect.addEventListener('click', () => postRoofLink('/api/roof/connect',
            'Controller claimed'));
    }

    const disconnect = document.getElementById('roof-disconnect');
    if (disconnect) {
        disconnect.addEventListener('click', () => postRoofLink('/api/roof/disconnect',
            'Handed back to the car'));
    }

    loadRoofStatus();
}

function loadRoofStatus() {
    fetch('/api/roof/status', { headers: AUTH_HEADERS })
        .then((r) => r.json())
        .then((data) => renderRoof(data))
        .catch((err) => {
            console.error('Roof status failed:', err);
            renderRoof({ connected: false, error: 'Could not reach the server.' });
        });
}

function renderRoof(data) {
    const state = document.getElementById('roof-state');
    const controls = document.getElementById('roof-controls');
    const errEl = document.getElementById('roof-error');
    if (!state || !controls) return;

    state.classList.remove('is-live', 'is-down');

    if (data && data.connected) {
        state.classList.add('is-live');
        document.getElementById('roof-state-text').textContent = 'Connected';
        controls.classList.remove('mx-hidden');
        if (errEl) errEl.textContent = '';

        document.getElementById('roof-version').textContent = data.version || '\u2013';
        document.getElementById('roof-port').textContent = data.port || '\u2013';

        if (data.speed_limit !== null && data.speed_limit !== undefined && !roofEditing) {
            document.getElementById('roof-speed').value = data.speed_limit;
            document.getElementById('roof-speed-value').textContent = data.speed_limit;
        }

        document.getElementById('roof-mode-value').textContent = data.mode_name || '\u2013';
        document.querySelectorAll('#roof-modes .mx-chip').forEach((btn) => {
            btn.classList.toggle('is-active', Number(btn.dataset.mode) === data.mode);
        });

        const auto = document.getElementById('roof-auto');
        const want = data.auto === 1;
        if (auto.checked !== want) auto.checked = want;
    } else {
        // Released is a deliberate state, not a fault, so it keeps the neutral
        // styling: painting it as an alarm would send the user chasing a fault
        // that is really just this switch.
        const released = !!(data && data.released);
        if (!released) state.classList.add('is-down');
        document.getElementById('roof-state-text').textContent =
            released ? 'Handed back' : 'Not connected';
        controls.classList.add('mx-hidden');
        if (errEl) {
            errEl.textContent = (data && data.error)
                ? data.error
                : 'Roof controller not found.';
        }
    }
}

function postRoof(url, value, successMsg) {
    fetch(url, {
        method: 'POST',
        headers: AUTH_HEADERS,
        body: JSON.stringify({ value: value })
    })
        .then((r) => r.json())
        .then((data) => {
            if (data.success) {
                renderRoof(data.roof);
                if (successMsg) showToast(successMsg, 'success');
                vibrate();
            } else {
                showToast(data.error || 'Rejected', 'error');
                loadRoofStatus();
            }
        })
        .catch((err) => {
            console.error('Roof update failed:', err);
            showToast('Roof controller error', 'error');
            loadRoofStatus();
        });
}

function postRoofLink(url, successMsg) {
    fetch(url, { method: 'POST', headers: AUTH_HEADERS, body: '{}' })
        .then((r) => r.json())
        .then((data) => {
            if (data.success) {
                renderRoof(data.roof);
                if (successMsg) showToast(successMsg, 'success');
                vibrate();
            } else {
                showToast(data.error || 'Rejected', 'error');
                loadRoofStatus();
            }
        })
        .catch((err) => {
            console.error('Roof link failed:', err);
            showToast('Roof controller error', 'error');
            loadRoofStatus();
        });
}

/* --------------------------------------------------------------- telemetry */

function esc(value) {
    return String(value === null || value === undefined ? '' : value)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function asNum(value, fallback) {
    const n = Number(value);
    return Number.isFinite(n) ? n : (fallback || 0);
}

function fmt(value, digits) {
    const n = Number(value);
    if (value === null || value === undefined || !Number.isFinite(n)) return '--';
    return n.toFixed(digits === undefined ? 0 : digits);
}

function useMph() {
    return currentSettings.use_mph !== false && currentSettings.use_mph !== 0;
}

function speedReading(t) {
    const kmh = Math.abs(asNum(t.speed_kmh));
    return useMph() ? kmh * 0.621371 : kmh;
}

function speedUnit() {
    return useMph() ? 'mph' : 'km/h';
}

function gearReading(t) {
    if (t.is_in_reverse || (asNum(t.speed_kmh) < 0 && asNum(t.gear) !== 0 && !t.is_in_neutral)) {
        return 'R';
    }
    if (t.is_in_neutral) return 'N';
    return asNum(t.gear) > 0 ? String(t.gear) : '--';
}

function tile(label, value, detail, tone) {
    return '<div class="mx-stat' + (tone ? ' is-' + tone : '') + '">'
        + '<span class="mx-stat-label">' + esc(label) + '</span>'
        + '<span class="mx-stat-value">' + esc(value) + '</span>'
        + (detail ? '<span class="mx-stat-detail">' + esc(detail) + '</span>' : '')
        + '</div>';
}

function pageNote(text, tone) {
    return '<p class="mx-page-note' + (tone ? ' is-' + tone : '') + '">' + esc(text) + '</p>';
}

function bar(label, valueText, fraction, tone) {
    const pct = Math.max(0, Math.min(100, fraction * 100));
    return '<div class="mx-meter' + (tone ? ' is-' + tone : '') + '">'
        + '<div class="mx-meter-head"><span class="mx-label">' + esc(label) + '</span>'
        + '<span class="mx-value">' + esc(valueText) + '</span></div>'
        + '<div class="mx-meter-track"><span class="mx-meter-fill" style="width:' + pct.toFixed(1) + '%"></span></div>'
        + '</div>';
}

function lapText(ms) {
    const n = asNum(ms);
    if (n <= 0) return '--';
    const total = n / 1000;
    const minutes = Math.floor(total / 60);
    const seconds = total - minutes * 60;
    return (minutes > 0 ? minutes + ':' : '') + seconds.toFixed(2).padStart(minutes > 0 ? 5 : 0, '0');
}

function renderOverview(t) {
    const speed = speedReading(t);
    const avgUnit = t.average_mpg_source === 'estimated' ? 'est mpg' : 'mpg';
    const coolantWarn = asNum(currentSettings.coolant_warn_f, 220);
    const coolant = asNum(t.coolant_temp_f);
    const fuel = asNum(t.fuel_level_percent);
    const voltage = asNum(t.voltage);
    const tires = Array.isArray(t.tire_pressure) ? t.tire_pressure : [];
    const minPsi = tires.length ? Math.min.apply(null, tires.map((v) => asNum(v))) : 0;
    const alerts = [t.check_engine_light, t.abs_warning, t.battery_warning, t.brake_warning,
        t.airbag_warning, t.seatbelt_warning, t.door_ajar, !t.oil_status,
        t.dtc_count > 0].filter(Boolean).length;

    return '<div class="mx-stat-grid">'
        + tile('Speed', fmt(speed, 0), speedUnit())
        + tile('RPM', fmt(t.rpm, 0), gearReading(t) === '--' ? '' : 'Gear ' + gearReading(t))
        + tile('Gear', gearReading(t), t.clutch_engaged ? 'Clutch in' : (t.is_in_neutral ? 'Neutral' : 'In gear'),
            gearReading(t) === 'R' ? 'warn' : (gearReading(t) === 'N' ? '' : 'ok'))
        + tile('Coolant', fmt(coolant, 0) + '\u00b0F', 'warn at ' + coolantWarn + '\u00b0F',
            coolant <= 0 ? '' : (coolant >= coolantWarn ? 'bad' : 'ok'))
        + tile('Fuel', fmt(fuel, 0) + '%', fmt(t.range_miles, 0) + ' mi range', fuel <= 15 ? 'warn' : '')
        + tile('Battery', fmt(voltage, 1) + ' V', t.battery_warning ? 'Charging fault' : 'Charging system',
            t.battery_warning || voltage < 12 ? 'bad' : (voltage < 12.5 ? 'warn' : 'ok'))
        + tile('Average MPG', fmt(t.average_mpg, 1), avgUnit)
        + tile('Instant MPG', t.instant_mpg_valid ? fmt(t.instant_mpg, 1) : '--', 'current consumption')
        + tile('Tire pressure', minPsi > 0 ? fmt(minPsi, 1) + ' psi' : '--', 'lowest corner',
            minPsi > 0 && minPsi < asNum(currentSettings.tire_low_psi, 28) ? 'bad' : '')
        + tile('Alerts', String(alerts), alerts ? 'see Diagnostics' : 'all clear', alerts ? 'warn' : 'ok')
        + '</div>'
        + (t.demo_mode ? pageNote('Demo mode is active: these readings are simulated.', '') : '');
}

function renderRpm(t) {
    const rpm = asNum(t.rpm);
    const redline = Math.max(1, asNum(currentSettings.redline_rpm, 7200));
    const shift = asNum(currentSettings.shift_rpm, 6500);
    const throttle = asNum(t.throttle_percent);
    const brake = asNum(t.brake_percent);
    const rpmTone = rpm >= redline ? 'bad' : (rpm >= shift ? 'warn' : '');
    return '<div class="mx-stat-grid">'
        + tile('Engine speed', fmt(rpm, 0), 'rpm', rpmTone)
        + tile('Speed', fmt(speedReading(t), 0), speedUnit())
        + tile('Gear', gearReading(t), t.gear_estimated ? 'estimated' : 'reported')
        + tile('Recommended gear', asNum(t.recommended_gear) > 0 ? String(t.recommended_gear) : '--', 'shift advisor')
        + '</div>'
        + bar('Engine speed', fmt(rpm, 0) + ' / ' + fmt(redline, 0) + ' rpm', rpm / redline, rpmTone)
        + bar('Throttle', fmt(throttle, 0) + '%', throttle / 100)
        + bar('Brake', fmt(brake, 0) + '%', brake / 100)
        + pageNote('Shift light ' + fmt(shift, 0) + ' rpm \u00b7 Redline ' + fmt(redline, 0) + ' rpm');
}

function renderTpms(t) {
    const names = ['FL', 'FR', 'RL', 'RR'];
    const labels = { FL: 'Front left', FR: 'Front right', RL: 'Rear left', RR: 'Rear right' };
    const pressures = Array.isArray(t.tire_pressure) ? t.tire_pressure : [];
    const temps = Array.isArray(t.tire_temp) ? t.tire_temp : [];
    const slips = Array.isArray(t.wheel_slip) ? t.wheel_slip : [];
    const last = Array.isArray(t.tpms_last_update_str) ? t.tpms_last_update_str : [];
    const low = asNum(currentSettings.tire_low_psi, 28);
    const high = asNum(currentSettings.tire_high_psi, 36);

    const tiles = names.map((name, i) => {
        const psi = asNum(pressures[i]);
        const temp = asNum(temps[i]);
        const slip = asNum(slips[i]);
        const tone = psi <= 0 ? '' : (psi < low ? 'bad' : (psi > high ? 'warn' : 'ok'));
        const parts = [];
        if (psi > 0) parts.push(fmt(temp, 0) + '\u00b0F');
        if (slip > 0.5) parts.push(fmt(slip, 0) + '% slip');
        if (last[i] && last[i] !== '--:--:--') parts.push(last[i]);
        return tile(labels[name] + ' (' + name + ')', psi > 0 ? fmt(psi, 1) + ' psi' : '--', parts.join(' \u00b7 '), tone);
    }).join('');

    return '<div class="mx-stat-grid">' + tiles + '</div>'
        + pageNote('TPMS link: ' + (t.tpms_connected ? 'connected' : 'no live feed')
            + ' \u00b7 target ' + fmt(low, 1) + '\u2013' + fmt(high, 1) + ' psi',
            t.tpms_connected ? 'ok' : '');
}

function renderEngine(t) {
    const coolantWarn = asNum(currentSettings.coolant_warn_f, 220);
    const coolant = asNum(t.coolant_temp_f);
    const voltage = asNum(t.voltage);
    const fuel = asNum(t.fuel_level_percent);
    const coolantTone = coolant <= 0 ? '' : (coolant >= coolantWarn ? 'bad' : 'ok');
    const voltageTone = t.battery_warning || voltage < 12 ? 'bad' : (voltage < 12.5 ? 'warn' : 'ok');
    return '<div class="mx-stat-grid">'
        + tile('Coolant temperature', fmt(coolant, 0) + '\u00b0F', 'warn at ' + coolantWarn + '\u00b0F', coolantTone)
        + tile('Oil pressure', t.oil_status ? 'OK' : 'LOW', 'pressure switch', t.oil_status ? 'ok' : 'bad')
        + tile('Battery voltage', fmt(voltage, 1) + ' V', t.battery_warning ? 'warning' : 'charging', voltageTone)
        + tile('Fuel level', fmt(fuel, 0) + '%', fmt(t.range_miles, 0) + ' mi range', fuel <= 15 ? 'warn' : '')
        + tile('Intake air', fmt(t.intake_temp_f, 0) + '\u00b0F', 'manifold')
        + tile('Ambient air', fmt(t.ambient_temp_f, 0) + '\u00b0F', 'outside')
        + tile('Mass air flow', fmt(t.maf, 2) + ' g/s', 'MAF sensor')
        + tile('Instant MPG', t.instant_mpg_valid ? fmt(t.instant_mpg, 1) : '--', 'current')
        + tile('Average MPG', fmt(t.average_mpg, 1), t.average_mpg_source === 'estimated' ? 'estimated' : (t.average_mpg_source || 'lifetime'))
        + tile('Range', fmt(t.range_miles, 0) + ' mi', 'estimated distance')
        + '</div>';
}

function renderGForce(t) {
    const lat = asNum(t.g_lateral);
    const lon = asNum(t.g_longitudinal);
    const total = Math.hypot(lat, lon);
    const latTone = Math.abs(lat) >= 1.0 ? 'warn' : '';
    const lonTone = Math.abs(lon) >= 1.0 ? 'warn' : '';
    return '<div class="mx-stat-grid">'
        + tile('Lateral G', (lat >= 0 ? '+' : '') + fmt(lat, 2), lat >= 0 ? 'turning left' : 'turning right', latTone)
        + tile('Longitudinal G', (lon >= 0 ? '+' : '') + fmt(lon, 2), lon >= 0 ? 'accelerating' : 'braking', lonTone)
        + tile('Total G', fmt(total, 2), 'combined load')
        + tile('Current lap', lapText(t.lap_time_ms), 'elapsed')
        + tile('Best lap', lapText(t.best_lap_ms), 'best so far')
        + '</div>'
        + bar('Lateral', (lat >= 0 ? '+' : '') + fmt(lat, 2) + ' g', Math.abs(lat) / 1.5, latTone)
        + bar('Longitudinal', (lon >= 0 ? '+' : '') + fmt(lon, 2) + ' g', Math.abs(lon) / 1.5, lonTone)
        + pageNote('Use \u201cSet G-force zero\u201d in Settings to zero the sensor at the current position.');
}

function renderDiagnostics(t) {
    const flags = [
        ['Check engine', t.check_engine_light, 'bad'],
        ['ABS', t.abs_warning, 'bad'],
        ['Oil pressure', !t.oil_status, 'bad'],
        ['Battery', t.battery_warning, 'bad'],
        ['Brake', t.brake_warning, 'bad'],
        ['Airbag', t.airbag_warning, 'bad'],
        ['Seatbelt', t.seatbelt_warning, 'warn'],
        ['Door ajar', t.door_ajar, 'warn'],
        ['Traction active', t.traction_control_active, 'warn'],
        ['Traction off', t.traction_control_off, 'warn'],
        ['High beam', t.high_beam_on || t.high_beams_on, 'info'],
        ['Fog lights', t.fog_light_on, 'info'],
        ['Headlights', t.headlights_on, 'info']
    ];
    const tiles = flags.map(([label, on, tone]) =>
        tile(label, on ? 'ON' : 'OFF', '', on ? tone : '')).join('');
    const codes = Array.isArray(t.dtc_codes) ? t.dtc_codes : [];
    const codeText = codes.length ? codes.map((c) => esc(c)).join(', ') : 'No stored trouble codes';
    const count = asNum(t.dtc_count, codes.length);
    const active = flags.filter((f) => f[1] && (f[2] === 'bad' || f[2] === 'warn')).length;
    return '<div class="mx-stat-grid">'
        + tile('Active warnings', String(active), active ? 'check the list below' : 'all clear', active ? 'warn' : 'ok')
        + tile('Stored trouble codes', String(count), count ? 'see below' : 'none reported', count ? 'warn' : 'ok')
        + tile('Wheel slip', fmt(Math.max.apply(null, [0].concat((t.wheel_slip || []).map((v) => asNum(v)))), 1) + '%', 'maximum corner')
        + tile('Diagnostics link', t.can_connected ? 'CAN live' : (t.demo_mode ? 'Simulated' : 'CAN offline'), 'vehicle bus',
            t.can_connected || t.demo_mode ? 'ok' : 'warn')
        + '</div>'
        + '<h3 class="mx-page-subhead">Telltales</h3>'
        + '<div class="mx-telltale-grid">' + tiles + '</div>'
        + '<h3 class="mx-page-subhead">Trouble codes</h3>'
        + '<p class="mx-dtc">' + codeText + '</p>';
}

function renderSystem(t) {
    const led = t.led || {};
    const range = asNum(t.transmission_range, -1);
    return '<div class="mx-stat-grid">'
        + tile('CAN bus', t.can_connected ? 'Live' : 'Offline', t.demo_mode ? 'demo simulation' : 'MCP2515 link',
            t.can_connected || t.demo_mode ? 'ok' : 'bad')
        + tile('TPMS receiver', t.tpms_connected ? 'Connected' : 'No feed', 'ESP32 serial link', t.tpms_connected ? 'ok' : '')
        + tile('LED strip', led.connected ? 'Connected' : 'No link', 'Arduino Nano', led.connected ? 'ok' : '')
        + tile('Data source', t.demo_mode ? 'Demo' : 'Live CAN', t.demo_mode ? 'simulated readings' : 'vehicle bus')
        + tile('Display state', t.sleeping ? 'Sleeping' : 'Awake', SCREENS[currentScreen] || '')
        + tile('Current screen', String(currentScreen), SCREENS[currentScreen] || '')
        + tile('Speed raw', String(t.speed_raw === undefined ? '--' : t.speed_raw), '0x201 speed field')
        + tile('Transmission range', range >= 0 ? String(range) : '--', 'decoded range value')
        + '</div>';
}

function renderSettingsPage() {
    const s = currentSettings;
    const seq = LED_NAMES[Number(s.led_sequence)] || s.led_sequence || '--';
    const clutch = CLUTCH_NAMES[Number(s.clutch_display_mode)] || s.clutch_display_mode || '--';
    const units = s.use_mph === false || s.use_mph === 0 ? 'km/h' : 'mph';
    return '<div class="mx-stat-grid">'
        + tile('Units', units, 'speed display')
        + tile('Brightness', s.brightness === undefined ? '--' : String(s.brightness), 'panel backlight')
        + tile('Volume', s.volume === undefined ? '--' : String(s.volume), 'alert sounds')
        + tile('Shift light', s.shift_rpm === undefined ? '--' : fmt(s.shift_rpm, 0), 'rpm')
        + tile('Redline', s.redline_rpm === undefined ? '--' : fmt(s.redline_rpm, 0), 'rpm')
        + tile('Tire low', s.tire_low_psi === undefined ? '--' : fmt(s.tire_low_psi, 1), 'psi')
        + tile('Tire high', s.tire_high_psi === undefined ? '--' : fmt(s.tire_high_psi, 1), 'psi')
        + tile('Coolant warning', s.coolant_warn_f === undefined ? '--' : fmt(s.coolant_warn_f, 0), '\u00b0F')
        + tile('LED sequence', seq, 'shift strip')
        + tile('Clutch display', clutch, 'gear readout')
        + tile('Theme', (s.theme_scheme || 'aurora') + ' \u00b7 ' + (s.theme_dark ? 'dark' : 'light'), 'shared with display')
        + '</div>'
        + pageNote('Changes are applied immediately using the controls below.');
}

const SCREEN_RENDERERS = [
    renderOverview, renderRpm, renderTpms, renderEngine,
    renderGForce, renderDiagnostics, renderSystem, renderSettingsPage
];

function renderScreen() {
    const host = document.getElementById('screen-content');
    if (!host) return;
    const t = latestTelemetry;
    if (!t) {
        host.innerHTML = '<p class="mx-hint">Waiting for telemetry&hellip;</p>';
        return;
    }
    const renderer = SCREEN_RENDERERS[currentScreen] || renderOverview;
    host.innerHTML = renderer(t);
}

/* ---------------------------------------------------------------- helpers */

let toastTimer = null;

function showToast(message, type) {
    const toast = document.getElementById('toast');
    if (!toast) return;
    toast.textContent = message;
    toast.className = 'mx-toast is-show' + (type === 'error' ? ' is-bad' : ' is-ok');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.className = 'mx-toast'; }, 2600);
}

function vibrate() {
    if ('vibrate' in navigator) navigator.vibrate(40);
}

function debounce(fn, wait) {
    let t = null;
    return function () {
        const args = arguments;
        clearTimeout(t);
        t = setTimeout(() => fn.apply(null, args), wait);
    };
}

/* ------------------------------------------------------------------- boot */

document.addEventListener('DOMContentLoaded', () => {
    initTheme();
    initScheme();
    buildScreens();
    initSocket();
    initSettings();
    initRoof();
    loadStatus();
    loadTelemetry();
    setInterval(loadTelemetry, 1000);

    document.getElementById('btn-prev').addEventListener('click', () => stepScreen(-1));
    document.getElementById('btn-next').addEventListener('click', () => stepScreen(1));

    document.addEventListener('keydown', (e) => {
        const tag = (e.target.tagName || '').toLowerCase();
        if (tag === 'input' || tag === 'select' || tag === 'textarea') return;
        if (e.key === 'ArrowLeft') {
            stepScreen(-1);
        } else if (e.key === 'ArrowRight') {
            stepScreen(1);
        }
    });

    document.body.addEventListener('touchmove', (e) => {
        if (e.touches.length > 1) e.preventDefault();
    }, { passive: false });
});
