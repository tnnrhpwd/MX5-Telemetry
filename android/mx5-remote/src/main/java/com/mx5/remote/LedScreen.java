package com.mx5.remote;

import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.SeekBar;
import android.widget.TextView;

import java.util.Locale;

/**
 * Everything the LED strip can be told to do, in one place.
 *
 * The strip used to be configured by editing constants in the Nano's sketch: pattern,
 * colors, redline and brightness were all compile-time, and the only control the app had
 * was a four-way pattern chip. This screen replaces that with the settings the firmware
 * now accepts at runtime, plus the strip's own STATUS: line so a dead strip stops looking
 * like a working one at zero rpm.
 *
 * Phone-only (piScreen() == -1): the Pi has no page for it, and nothing here is safe to
 * operate while driving.
 */
public class LedScreen extends Screen {

    /** Fill patterns, shared with the Settings page's row so the two cannot drift. */
    public static final String[] SEQ_NAMES =
            {"Center out", "Left to right", "Right to left", "Center in"};
    public static final int[] SEQ_VALUES = {1, 2, 3, 4};

    private static final String[] MODE_NAMES = {"Gradient", "Wash"};
    private static final int[] MODE_VALUES = {0, 1};

    /**
     * Where each of the six stops sits between "Start RPM" and "Full at", as a fraction
     * of that span. The first stop is the start RPM and the last is the full RPM.
     */
    private static final float[] STOP_FRACTIONS = {0f, 0.21f, 0.41f, 0.66f, 0.85f, 1f};

    /**
     * What the editor starts from, and what the strip boots with.
     *
     * These are `Palette.ENGINE_RAMP`'s colours: blue at idle to red at the redline. They
     * used to be a different blue (`0a84ff`) and a different red (`ef4444`), so the
     * screen showed colours the strip would never produce.
     */
    private static final String[] DEFAULT_COLOURS =
            {"0000ff", "00dcff", "00d700", "ffd500", "ff8000", "ff0000"};

    private static final int DEFAULT_START_RPM = 0;
    private static final int DEFAULT_FULL_RPM = 6800;

    private static final String PREF_FOLLOW_THEME = "led_follow_theme";

    private Host host;
    private Palette palette;
    private Ui.Panel panel;

    private Ui.Pill enabled, followTheme, shiftOn;
    private SliderRow brightness, startRpmSlider, fullAt, shiftRpm, shiftHz;
    private Chips sequence, colorMode;
    private final Swatches[] stopSwatches = new Swatches[6];
    private Swatches shiftColour;

    private TextView diagnostics, diagnostics2;

    /** The six stop colors as rrggbb, and the rpm range the ramp covers. */
    private final String[] stopColours = DEFAULT_COLOURS.clone();
    private int startRpm = DEFAULT_START_RPM;
    private int fullRpm = DEFAULT_FULL_RPM;
    private String shiftHex = "ff0000";

    @Override
    public String title() {
        return "LED Strip";
    }

    @Override
    public String shortTitle() {
        return "LED";
    }

    @Override
    public String eyebrow() {
        return "Lighting";
    }

    @Override
    public int hue() {
        return 1;
    }

    @Override
    public int piScreen() {
        return -1;
    }

    @Override
    public View build(Context c, Palette p, Host h) {
        host = h;
        palette = p;
        panel = new Ui.Panel(c, p, "LIGHTING", "LED Strip", p.primary);

        LinearLayout left = Ui.column(c);
        LinearLayout right = Ui.column(c);

        // -- strip ------------------------------------------------------------
        left.addView(sectionLabel(c, p, "STRIP"));

        enabled = new Ui.Pill(c, p, p.accent);
        enabled.setOnClickListener(v -> {
            enabled.setOn(!enabled.isOn());
            push("led_enabled", enabled.isOn() ? 1 : 0);
        });
        left.addView(pillRow(c, p, "Strip on", enabled));

        brightness = new SliderRow(c, p, "Brightness", 0, 255, 5, 255, "", p.accent, null)
                .onRelease(() -> push("led_brightness", brightness.value()));
        left.addView(brightness);

        sequence = new Chips(c, p, SEQ_NAMES, SEQ_VALUES, p.accent,
                v -> push("led_sequence", v));
        left.addView(sequence, wrap(c));

        colorMode = new Chips(c, p, MODE_NAMES, MODE_VALUES, p.primary,
                v -> push("led_color_mode", v));
        left.addView(colorMode, wrap(c));

        // -- ramp -------------------------------------------------------------
        left.addView(sectionGap(c, p, "COLOR RAMP", 1));

        followTheme = new Ui.Pill(c, p, p.primary);
        followTheme.setOn(prefs(c).getBoolean(PREF_FOLLOW_THEME, true));
        followTheme.setOnClickListener(v -> {
            boolean on = !followTheme.isOn();
            followTheme.setOn(on);
            // The shell is what derives a ramp from the palette, so it has to be asked.
            prefs(c).edit().putBoolean(PREF_FOLLOW_THEME, on).apply();
            if (on && host != null) {
                host.reapplyTheme();
            }
        });
        left.addView(pillRow(c, p, "Follow theme", followTheme));

        // "Start RPM" is where the bar begins: below it the strip is dark, at it the first
        // LED lights. 0 keeps the original behaviour (idle marker from 0 rpm up).
        startRpmSlider = new SliderRow(c, p, "Start RPM", 0, 7900, 100, DEFAULT_START_RPM,
                " rpm", p.accent, v -> {
                    startRpm = v;
                    if (startRpm >= fullRpm) {
                        fullRpm = Math.min(8000, startRpm + 100);
                        fullAt.setValue(fullRpm);
                    }
                }).onRelease(this::pushRamp);
        left.addView(startRpmSlider);

        // "Full at" is the engine speed at which the strip is completely lit.
        fullAt = new SliderRow(c, p, "Full at", 2000, 8000, 100, DEFAULT_FULL_RPM, " rpm",
                p.primary, v -> {
                    fullRpm = v;
                    if (startRpm >= fullRpm) {
                        startRpm = Math.max(0, fullRpm - 100);
                        startRpmSlider.setValue(startRpm);
                    }
                }).onRelease(this::pushRamp);
        left.addView(fullAt);

        for (int i = 0; i < stopSwatches.length; i++) {
            final int index = i;
            stopSwatches[i] = new Swatches(c, p, stopLabel(i) + " color", stopColours[i],
                    v -> {
                        stopColours[index] = v;
                        stopEditingLocally(c);
                        pushRamp();
                    });
            left.addView(stopRow(c, p, stopLabel(i), stopSwatches[i]));
        }

        // -- shift light ------------------------------------------------------
        right.addView(sectionLabel(c, p, "SHIFT LIGHT"));

        shiftOn = new Ui.Pill(c, p, p.bad);
        shiftOn.setOnClickListener(v -> {
            boolean on = !shiftOn.isOn();
            shiftOn.setOn(on);
            // Zero is the firmware's "no shift light" value; there is no second flag.
            push("led_shift_rpm", on ? shiftRpm.value() : 0);
        });
        right.addView(pillRow(c, p, "Flash on shift", shiftOn));

        shiftRpm = new SliderRow(c, p, "Start at", 2000, 8000, 100, 6300, " rpm", p.bad, null)
                .onRelease(() -> {
                    if (shiftOn.isOn()) {
                        push("led_shift_rpm", shiftRpm.value());
                    }
                });
        right.addView(shiftRpm);

        shiftHz = new SliderRow(c, p, "Flash rate", 2, 15, 1, 8, " Hz", p.bad, null)
                .onRelease(() -> push("led_shift_hz", shiftHz.value()));
        right.addView(shiftHz);

        shiftColour = new Swatches(c, p, "Shift light color", shiftHex, v -> {
            shiftHex = v;
            // Same rule as a ramp stop: a hand-picked color means the theme no longer owns
            // the strip, or the next scheme change would silently overwrite it.
            stopEditingLocally(c);
            push("led_shift_color", v);
        });
        right.addView(stopRow(c, p, "Color", shiftColour));

        // -- diagnostics ------------------------------------------------------
        right.addView(sectionGap(c, p, "DIAGNOSTICS", 1));

        diagnostics = Ui.label(c, 12f, p.text);
        diagnostics.setTypeface(Typeface.DEFAULT_BOLD);
        right.addView(diagnostics);

        diagnostics2 = Ui.label(c, 10f, p.textDim);
        right.addView(diagnostics2);

        LinearLayout actions = Ui.row(c);
        actions.addView(actionButton(c, p, "Self test", () -> command("SELFTEST")), Ui.cell(c, 3));
        actions.addView(actionButton(c, p, "Identify", () -> command("IDENTIFY")), Ui.cell(c, 3));
        right.addView(actions, wrap(c));

        if (isNarrow(c)) {
            LinearLayout stack = Ui.column(c);
            stack.addView(left);
            stack.addView(right);
            ScrollView scroller = new ScrollView(c);
            scroller.setFillViewport(false);
            scroller.addView(stack, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            panel.body.addView(scroller, Ui.fillHeight());
        } else {
            LinearLayout columns = Ui.row(c);
            columns.setGravity(Gravity.TOP);
            columns.setLayoutParams(Ui.fillHeight());
            columns.addView(left, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.MATCH_PARENT, 1f));
            columns.addView(right, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.MATCH_PARENT, 1f));
            panel.body.addView(columns);
        }
        return panel;
    }

    /**
     * The strip's own view of itself, polled with the rest of the telemetry.
     *
     * This is the whole point of the STATUS: line: "not answering", "no CAN" and a real
     * zero rpm used to be indistinguishable from the phone.
     */
    @Override
    public void bind(Telemetry t) {
        if (diagnostics == null) {
            return;
        }
        Telemetry.Led led = t.led;
        String state;
        int color;
        if (led == null || !led.connected) {
            state = "Strip: not answering";
            color = palette == null ? 0xFFFF8C32 : palette.warn;
        } else if (!led.can) {
            state = "Strip: CAN controller down";
            color = palette == null ? 0xFFEF4444 : palette.bad;
        } else if (led.error) {
            state = "Strip: no engine frames";
            color = palette == null ? 0xFFEF4444 : palette.bad;
        } else if (!led.enabled) {
            state = "Strip: off";
            color = palette == null ? 0xFF9BA1AB : palette.textDim;
        } else {
            state = "Strip: OK";
            color = palette == null ? 0xFF22C55E : palette.good;
        }
        diagnostics.setText(state);
        diagnostics.setTextColor(color);
        diagnostics2.setText(led == null || !led.connected
                ? "No status from the Nano"
                : String.format(Locale.US,
                        "%d fps \u00b7 last %s \u00b7 start %d \u00b7 full %d rpm \u00b7 %d Hz",
                        led.fps, led.lastId.isEmpty() ? "--" : led.lastId,
                        led.startRpm, led.fullRpm, led.shiftHz));
    }

    @Override
    public void applyStatus(org.json.JSONObject status) {
        if (enabled == null) {
            return;
        }
        org.json.JSONObject s = status.optJSONObject("settings");
        if (s == null) {
            return;
        }
        enabled.setOn(s.optInt("led_enabled", 1) != 0);
        // -1 means the Pi has never been told, so the strip is still on its own default.
        // Showing the firmware's boot value is the only honest guess; 180 was an invented
        // number that disagreed with the strip the moment the screen opened.
        int level = s.optInt("led_brightness", -1);
        brightness.setValue(level < 0 ? 255 : level);
        sequence.select(s.optInt("led_sequence", 1));
        colorMode.select(s.optInt("led_color_mode", 0));

        int shift = s.optInt("led_shift_rpm", 6300);
        shiftOn.setOn(shift != 0);
        if (shift != 0) {
            shiftRpm.setValue(shift);
        }
        shiftHz.setValue(s.optInt("led_shift_hz", 8));
        shiftHex = s.optString("led_shift_color", "ff0000");
        shiftColour.select(shiftHex);

        applyRamp(s.optString("led_ramp", ""));
    }

    /** Parse "<rpm>:<rrggbb>,..." back into colors, start RPM and full RPM. */
    private void applyRamp(String ramp) {
        if (ramp == null || ramp.isEmpty()) {
            return;
        }
        String[] parts = ramp.split(",");
        int n = Math.min(parts.length, stopColours.length);
        if (n < 2) {
            return;
        }
        for (int i = 0; i < n; i++) {
            int colon = parts[i].indexOf(':');
            if (colon <= 0) {
                continue;
            }
            String color = parts[i].substring(colon + 1).trim().toLowerCase(Locale.US);
            if (color.matches("[0-9a-f]{6}")) {
                stopColours[i] = color;
                if (stopSwatches[i] != null) {
                    stopSwatches[i].select(color);
                }
            }
        }
        int newFull = fullRpm;
        int newStart = startRpm;
        try {
            int lastColon = parts[n - 1].indexOf(':');
            int last = Integer.parseInt(parts[n - 1].substring(0, lastColon));
            if (last >= 2000 && last <= 8000) {
                newFull = last;
            }
        } catch (RuntimeException ignored) {
            // A malformed ramp leaves the previous scale alone rather than zeroing it.
        }
        try {
            int firstColon = parts[0].indexOf(':');
            int first = Integer.parseInt(parts[0].substring(0, firstColon));
            if (first >= 0 && first <= 7900 && first < newFull) {
                newStart = first;
            }
        } catch (RuntimeException ignored) {
            // Keep the previous start when the first stop is malformed.
        }
        if (newStart >= newFull) {
            newStart = Math.max(0, newFull - 100);
        }
        fullRpm = newFull;
        startRpm = newStart;
        if (fullAt != null) {
            fullAt.setValue(fullRpm);
        }
        if (startRpmSlider != null) {
            startRpmSlider.setValue(startRpm);
        }
    }

    /**
     * A hand-picked color means the user is no longer following the theme.
     *
     * Without this the next theme change would silently overwrite what they just chose,
     * which reads as the setting not working.
     */
    private void stopEditingLocally(Context c) {
        if (followTheme.isOn()) {
            followTheme.setOn(false);
            prefs(c).edit().putBoolean(PREF_FOLLOW_THEME, false).apply();
        }
    }

    private SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("mx5", Context.MODE_PRIVATE);
    }

    /** Build the six stops and send them as one RAMP:, start RPM first, full RPM last. */
    private void pushRamp() {
        if (startRpm >= fullRpm) {
            startRpm = Math.max(0, fullRpm - 100);
        }
        int span = fullRpm - startRpm;
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < stopColours.length; i++) {
            int rpm;
            if (i == 0) {
                rpm = startRpm;
            } else if (i == stopColours.length - 1) {
                rpm = fullRpm;
            } else {
                rpm = Math.round((startRpm + span * STOP_FRACTIONS[i]) / 100f) * 100;
            }
            if (i > 0) {
                sb.append(',');
            }
            sb.append(rpm).append(':').append(stopColours[i]);
        }
        push("led_ramp", sb.toString());
    }

    private static String stopLabel(int index) {
        return "S" + (index + 1) + " \u00b7 " + Math.round(STOP_FRACTIONS[index] * 100) + "%";
    }

    private void push(String name, Object value) {
        new Thread(() -> {
            try {
                org.json.JSONObject r = host.pi().updateSetting(name, value);
                if (!r.optBoolean("success")) {
                    String err = r.optString("error", "Rejected");
                    panel.post(() -> host.toast(err, true));
                }
            } catch (Exception e) {
                panel.post(() -> host.toast("Could not reach the Pi", true));
            }
        }).start();
    }

    private void command(String name) {
        new Thread(() -> {
            try {
                org.json.JSONObject r = host.pi().ledCommand(name);
                if (!r.optBoolean("success")) {
                    String err = r.optString("error", "Rejected");
                    panel.post(() -> host.toast(err, true));
                }
            } catch (Exception e) {
                panel.post(() -> host.toast("Could not reach the Pi", true));
            }
        }).start();
    }

    private static LinearLayout.LayoutParams wrap(Context c) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin = Ui.dp(c, 2);
        return p;
    }

    private static TextView sectionLabel(Context c, Palette p, String text) {
        TextView t = Ui.caps(c, Ui.eyebrow(c), p.primary);
        t.setLetterSpacing(0.16f);
        t.setText(text);
        t.setPadding(0, Ui.dp(c, Ui.S5), 0, Ui.dp(c, Ui.S2));
        return t;
    }

    /** A heading that also claims a share of the column's leftover height. */
    private static TextView sectionGap(Context c, Palette p, String text, int weight) {
        TextView t = sectionLabel(c, p, text);
        if (isNarrow(c)) {
            return t;
        }
        t.setGravity(Gravity.BOTTOM);
        t.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, weight));
        return t;
    }

    private static LinearLayout pillRow(Context c, Palette p, String label, Ui.Pill pill) {
        LinearLayout r = Ui.row(c);
        r.setPadding(0, Ui.dp(c, Ui.S3), 0, 0);
        TextView t = Ui.label(c, Ui.body(c), p.text);
        t.setText(label);
        r.addView(t);
        r.addView(Ui.gap(c));
        r.addView(pill);
        return r;
    }

    private static LinearLayout stopRow(Context c, Palette p, String label, View swatches) {
        LinearLayout r = Ui.row(c);
        r.setGravity(Gravity.CENTER_VERTICAL);
        r.setPadding(0, Ui.dp(c, 2), 0, 0);
        TextView t = Ui.caps(c, Ui.eyebrow(c), p.textDim);
        t.setText(label);
        t.setMinWidth(Ui.dp(c, 62));
        r.addView(t);
        r.addView(swatches, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        return r;
    }

    private static TextView actionButton(Context c, Palette p, String label, Runnable action) {
        TextView b = Ui.label(c, Ui.labelSize(c), p.text);
        b.setText(label);
        b.setTypeface(Ui.bold());
        b.setGravity(Gravity.CENTER);
        b.setPadding(Ui.dp(c, 8), Ui.dp(c, 11), Ui.dp(c, 8), Ui.dp(c, 11));
        b.setBackground(Ui.glassCard(c, p, 12f));
        b.setClickable(true);
        b.setFocusable(true);
        b.setOnClickListener(v -> action.run());
        return b;
    }

    /**
     * A color control: shows the current RGB value, its saturation and brightness, and
     * opens an HSV picker on tap.
     *
     * It replaces the old fixed eight-dot swatch row. Any hue, saturation and per-stop
     * brightness can now be chosen; the strip's top Brightness slider remains the master
     * global scale on top of the per-stop values.
     */
    static class Swatches extends LinearLayout {

        private final Palette palette;
        private final View chip;
        private final TextView hexLabel;
        private final TextView svLabel;
        private final String title;
        private final ScreenHostCallback onPick;
        private String selected;

        Swatches(Context c, Palette p, String title, String selected,
                 ScreenHostCallback onPick) {
            super(c);
            this.palette = p;
            this.title = title;
            this.onPick = onPick;
            setOrientation(HORIZONTAL);
            setGravity(Gravity.CENTER_VERTICAL);
            setPadding(Ui.dp(c, 5), Ui.dp(c, 4), Ui.dp(c, 8), Ui.dp(c, 4));
            setBackground(Ui.glassCard(c, p, 12f));
            setClickable(true);
            setFocusable(true);

            chip = new View(c);
            LinearLayout.LayoutParams chipLp =
                    new LinearLayout.LayoutParams(Ui.dp(c, 22), Ui.dp(c, 22));
            chipLp.setMargins(0, 0, Ui.dp(c, 8), 0);
            addView(chip, chipLp);

            hexLabel = Ui.label(c, Ui.labelSize(c), p.text);
            hexLabel.setTypeface(Typeface.MONOSPACE);
            addView(hexLabel);

            svLabel = Ui.tnum(Ui.label(c, 10f, p.textDim));
            LinearLayout.LayoutParams svLp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            svLp.leftMargin = Ui.dp(c, 12);
            addView(svLabel, svLp);

            setOnClickListener(v -> showColorPicker(getContext(), palette, this.title,
                    this.selected, hex -> {
                        select(hex);
                        this.onPick.onPick(hex);
                    }));
            select(selected);
        }

        /** Show this color; any rrggbb is accepted, not just the old preset list. */
        void select(String hex) {
            selected = normalizeHex(hex);
            int color = colorOf(selected);
            GradientDrawable bg = Ui.rounded(getContext(), color, 5f);
            bg.setStroke(Ui.dp(getContext(), 2), palette.text);
            chip.setBackground(bg);
            hexLabel.setText("#" + selected.toUpperCase(Locale.US));
            hexLabel.setTextColor(palette.text);
            float[] hsv = new float[3];
            Color.colorToHSV(color, hsv);
            svLabel.setText(String.format(Locale.US, "Sat %d%% \u00b7 Bright %d%%",
                    Math.round(hsv[1] * 100f), Math.round(hsv[2] * 100f)));
        }
    }

    /** Small callback used by the HSV slider rows so no Java functional types are needed. */
    interface IntSetter {
        void set(int value);
    }

    /** One labelled color slider: the value above its bar. */
    private static LinearLayout colorSlider(Context c, Palette p, String name,
                                            int max, int initial, String suffix,
                                            IntSetter setter) {
        final TextView label = Ui.label(c, 11f, p.text);
        final SeekBar bar = new SeekBar(c);
        bar.setMax(max);
        bar.setProgress(Math.max(0, Math.min(max, initial)));
        final String prefix = name + ": ";
        final Runnable sync = () -> label.setText(prefix + bar.getProgress() + suffix);
        sync.run();
        bar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() {
            @Override
            public void onProgressChanged(SeekBar seekBar, int progress, boolean fromUser) {
                sync.run();
                setter.set(progress);
            }

            @Override
            public void onStartTrackingTouch(SeekBar seekBar) {
            }

            @Override
            public void onStopTrackingTouch(SeekBar seekBar) {
            }
        });
        LinearLayout block = Ui.column(c);
        block.addView(label);
        block.addView(bar);
        return block;
    }

    /** Hue 0-360, Saturation 0-100, Brightness 0-100 -> any RGB color for one ramp stop. */
    private static void showColorPicker(Context c, Palette p, String title, String initialHex,
                                        ScreenHostCallback onPick) {
        int initial = colorOf(normalizeHex(initialHex));
        float[] hsv = new float[3];
        Color.colorToHSV(initial, hsv);
        final int[] vals = {
                Math.round(hsv[0]),
                Math.round(hsv[1] * 100f),
                Math.round(hsv[2] * 100f)
        };
        final String[] chosen = {normalizeHex(initialHex)};

        LinearLayout box = Ui.column(c);
        box.setPadding(Ui.dp(c, 18), Ui.dp(c, 10), Ui.dp(c, 18), Ui.dp(c, 4));
        final View preview = new View(c);
        box.addView(preview, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(c, 44)));
        final TextView hexLabel = Ui.label(c, 14f, p.text);
        hexLabel.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);

        final Runnable refresh = () -> {
            // HSVToColor takes hue in degrees (0..360), saturation and value as 0..1.
            int color = Color.HSVToColor(new float[]{
                    vals[0] % 360, vals[1] / 100f, vals[2] / 100f});
            chosen[0] = String.format(Locale.US, "%06x", color & 0xFFFFFF);
            preview.setBackground(Ui.rounded(c, 0xFF000000 | color, 8f));
            hexLabel.setText("#" + chosen[0].toUpperCase(Locale.US));
        };

        LinearLayout satBright = Ui.column(c);
        satBright.setPadding(Ui.dp(c, 14), 0, 0, 0);
        satBright.addView(colorSlider(c, p, "Saturation", 100, vals[1], "%", v -> {
            vals[1] = v;
            refresh.run();
        }));
        satBright.addView(colorSlider(c, p, "Brightness", 100, vals[2], "%", v -> {
            vals[2] = v;
            refresh.run();
        }));
        LinearLayout hexRow = Ui.row(c);
        hexRow.setPadding(0, Ui.dp(c, 8), 0, 0);
        hexRow.addView(hexLabel);
        hexRow.addView(satBright, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        box.addView(hexRow);

        box.addView(colorSlider(c, p, "Hue", 360, vals[0], "\u00b0", v -> {
            vals[0] = v;
            refresh.run();
        }));
        refresh.run();

        new AlertDialog.Builder(c)
                .setTitle(title)
                .setView(box)
                .setPositiveButton("Set", (d, w) -> onPick.onPick(chosen[0]))
                .setNegativeButton("Cancel", null)
                .show();
    }

    private static String normalizeHex(String hex) {
        if (hex != null) {
            String s = hex.trim().toLowerCase(Locale.US);
            if (s.matches("[0-9a-f]{6}")) {
                return s;
            }
        }
        return "000000";
    }

    private static int colorOf(String hex) {
        try {
            return 0xFF000000 | Integer.parseInt(hex, 16);
        } catch (NumberFormatException e) {
            return 0xFF808080;
        }
    }

    /** The one callback a swatch row needs, so it does not depend on the whole screen. */
    interface ScreenHostCallback {
        void onPick(String hex);
    }
}
