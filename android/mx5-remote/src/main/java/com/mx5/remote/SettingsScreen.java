package com.mx5.remote;

import android.app.AlertDialog;
import android.content.Context;
import android.graphics.drawable.GradientDrawable;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Everything the webapp's settings panel exposes, plus the Pi's own state. */
public class SettingsScreen extends Screen {

    private Host host;
    private Palette palette;
    private Ui.Panel panel;

    private SliderRow brightness, volume, shiftRpm, redlineRpm, tireLow, tireHigh, coolantWarn;
    private Chips clutchMode;
    private Chips overviewMode;
    private Ui.Pill useMph, demoMode;
    private TextView ledSummary;

    private static final String[] CLUTCH_NAMES = {"Gear", "C for clutch", "S for shifting", "Dash"};
    private static final int[] CLUTCH_VALUES = {0, 1, 2, 3};

    @Override
    public String title() {
        return "Settings";
    }

    @Override
    public String shortTitle() {
        return "Setup";
    }

    @Override
    public String eyebrow() {
        return "Configuration";
    }

    @Override
    public int piScreen() {
        return 7;
    }

    @Override
    public View build(Context c, Palette p, Host h) {
        host = h;
        palette = p;
        panel = new Ui.Panel(c, p, "CONFIGURATION", "Settings", p.accent);
        panel.setBodyScrolls(true);

        LinearLayout columns = Ui.row(c);
        columns.setGravity(android.view.Gravity.TOP);
        columns.setLayoutParams(new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT));

        // -- left: scheme, display, sound, units ----------------------------
        LinearLayout left = Ui.column(c);
        left.addView(sectionLabel(c, p, "COLOR SCHEME"));
        left.addView(schemePicker(c, p, host));
        left.addView(sectionLabel(c, p, "OVERVIEW PAGE"));

        // Default keeps the Overview's semantic colours (RPM ramp, cyan speed, white
        // gear); Follow scheme repaints every decorative element from the active
        // scheme while real warnings stay red/orange/green.
        overviewMode = new Chips(c, p, new String[]{"Default", "Follow scheme"}, new int[]{0, 1},
                p.primary, v -> {
                    push("overview_follow_scheme", v);
                    host.refreshNow();
                });
        left.addView(overviewMode, wrap(c));
        left.addView(sectionLabel(c, p, "DISPLAY AND SOUND"));

        brightness = new SliderRow(c, p, "Brightness", 10, 100, 5, 80, "%", p.accent,
                v -> push("brightness", v));
        volume = new SliderRow(c, p, "Volume", 0, 100, 5, 70, "%", p.accent,
                v -> push("volume", v));
        left.addView(brightness);
        left.addView(volume);

        useMph = new Ui.Pill(c, p, p.accent);
        useMph.setOnClickListener(v -> {
            useMph.setOn(!useMph.isOn());
            push("use_mph", useMph.isOn() ? 1 : 0);
        });
        left.addView(pillRow(c, p, "Speed in mph", useMph));

        demoMode = new Ui.Pill(c, p, p.primary);
        // The Pi ships with demo mode off, and nothing has been read yet, so the
        // pill must not claim ON before the first status arrives.
        demoMode.setOn(false);
        demoMode.setOnClickListener(v -> {
            demoMode.setOn(!demoMode.isOn());
            push("demo_mode", demoMode.isOn() ? 1 : 0);
        });
        left.addView(pillRow(c, p, "Demo mode", demoMode));

        left.addView(sectionGap(c, p, "SHIFT LIGHT"));
        shiftRpm = new SliderRow(c, p, "Shift at", 4000, 7500, 100, 6500, " rpm", p.primary,
                v -> push("shift_rpm", v));
        redlineRpm = new SliderRow(c, p, "Redline", 5000, 8000, 100, 7200, " rpm", p.primary,
                v -> push("redline_rpm", v));
        left.addView(shiftRpm);
        left.addView(redlineRpm);

        // Both halves are attached at the end, because how they are arranged depends on the
        // width, and that is not known until here.

        // -- right: vehicle thresholds and LED behavior ---------------------
        LinearLayout right = Ui.column(c);
        right.addView(sectionLabel(c, p, "TIRE PRESSURE"));

        tireLow = new SliderRow(c, p, "Low warning", 15, 40, 1, 28, " psi", p.warn,
                v -> push("tire_low_psi", v));
        tireHigh = new SliderRow(c, p, "High warning", 25, 55, 1, 36, " psi", p.warn,
                v -> push("tire_high_psi", v));
        right.addView(tireLow);
        right.addView(tireHigh);

        right.addView(sectionGap(c, p, "ENGINE WARNING"));
        coolantWarn = new SliderRow(c, p, "Coolant warn", 180, 260, 5, 220, "\u00b0F", p.bad,
                v -> push("coolant_warn", v));
        right.addView(coolantWarn);

        right.addView(sectionGap(c, p, "LED STRIP"));
        // One line that says what the strip is doing and gets out of the way. Everything
        // that used to be edited here - pattern, colors, brightness, shift point - moved
        // to its own screen, because eleven controls in a settings column is not a control
        // surface, and the strip's own health had nowhere to appear at all.
        ledSummary = Ui.label(c, Ui.body(c), p.accent);
        ledSummary.setTypeface(Ui.bold());
        ledSummary.setPadding(Ui.dp(c, Ui.S4), Ui.dp(c, Ui.S4), Ui.dp(c, Ui.S4), Ui.dp(c, Ui.S4));
        ledSummary.setBackground(Ui.ripple(c, Ui.haze(p.accent), p.tileTop(), 14f));
        ledSummary.setClickable(true);
        ledSummary.setFocusable(true);
        ledSummary.setOnClickListener(v -> host.openScreen(LedScreen.class));
        right.addView(ledSummary, wrap(c));

        right.addView(sectionGap(c, p, "CLUTCH DISPLAY"));
        clutchMode = new Chips(c, p, CLUTCH_NAMES, CLUTCH_VALUES, p.primary,
                v -> push("clutch_display_mode", v));
        right.addView(clutchMode, wrap(c));

        right.addView(sectionGap(c, p, "TRIP COMPUTER"));
        TextView resetMpg = actionButton(c, p, "Clear MPG and range totals", p.warn);
        resetMpg.setOnClickListener(v -> confirmResetMpg(c));
        right.addView(resetMpg, wrap(c));

        // Both halves are attached here rather than as they are built, because how they are
        // arranged depends on the width.
        if (isNarrow(c)) {
            // One column on a phone. Two columns of sliders do not fit 380dp: the left
            // slider's value label lands on top of the right column's heading and the track
            // runs underneath it, which reads as a broken screen. The panel body is the
            // ScrollView, so the list scrolls instead of being cut off at the bottom.
            LinearLayout stack = Ui.column(c);
            stack.addView(left);
            stack.addView(right);
            panel.body.addView(stack, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));
        } else {
            columns.addView(left, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            columns.addView(right, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            panel.body.addView(columns, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));
        }
        return panel;
    }

    private static LinearLayout.LayoutParams wrap(Context c) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin = Ui.dp(c, 2);
        return p;
    }

    /**
     * All twelve schemes in one three-column grid. Each card shows that scheme's two
     * seeds as a gradient strip and its name; the active one gets an accent ring. Tapping
     * a card switches straight to it instead of stepping through the list one click at a
     * time.
     */
    private static View schemePicker(Context c, Palette p, Host host) {
        LinearLayout grid = Ui.column(c);
        String current = host.currentScheme();
        int cols = 3;
        int total = Palette.SCHEMES.length + 1;   // the twelve presets plus Custom
        LinearLayout row = null;
        for (int i = 0; i < total; i++) {
            if (i % cols == 0) {
                row = Ui.row(c);
                row.setLayoutParams(new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
                grid.addView(row);
            }
            // The Custom card shows the owner's current pair, so its strip previews
            // exactly what tapping it will apply.
            Palette.Scheme s = (i < Palette.SCHEMES.length)
                    ? Palette.SCHEMES[i] : Palette.scheme(Palette.CUSTOM_ID);
            boolean on = s.id.equals(current);

            LinearLayout cell = Ui.column(c);
            cell.setGravity(android.view.Gravity.CENTER);
            cell.setPadding(Ui.dp(c, 7), Ui.dp(c, 8), Ui.dp(c, 7), Ui.dp(c, 8));
            cell.setClickable(true);
            cell.setFocusable(true);
            GradientDrawable bg;
            if (on) {
                bg = Ui.rounded(c, Palette.alpha(p.accent, p.dark ? 0.20f : 0.12f), 13f);
                bg.setStroke(Math.max(1, Ui.dp(c, 2)),
                        Palette.mix(p.accent, p.text, p.dark ? 0.15f : 0.05f));
            } else {
                bg = Ui.glassCard(c, p, 13f);
            }
            cell.setBackground(bg);

            View strip = new View(c);
            GradientDrawable grad = new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,
                    new int[]{s.a, s.b});
            grad.setCornerRadius(Ui.dp(c, 99));
            strip.setBackground(grad);
            cell.addView(strip, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(c, 6)));

            TextView name = Ui.label(c, Ui.labelSize(c), p.text);
            name.setText(s.name);
            name.setSingleLine(true);
            name.setEllipsize(android.text.TextUtils.TruncateAt.END);
            name.setGravity(android.view.Gravity.CENTER);
            if (on) {
                name.setTypeface(Ui.bold());
            }
            LinearLayout.LayoutParams nlp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            nlp.topMargin = Ui.dp(c, 5);
            cell.addView(name, nlp);

            final String id = s.id;
            cell.setOnClickListener(v -> host.setScheme(id));
            row.addView(cell, Ui.cell(c, 3));
        }
        // Pad the last row if the scheme list ever stops dividing evenly.
        int remainder = total % cols;
        if (remainder != 0 && row != null) {
            for (int i = remainder; i < cols; i++) {
                row.addView(new View(c), Ui.cell(c, 3));
            }
        }
        // With Custom active, the two seed colours are editable right under the grid.
        // Each row reuses the LED screen's HSV picker, so any hue, saturation and
        // brightness can be chosen rather than a fixed swatch list.
        if (Palette.CUSTOM_ID.equals(current)) {
            String hexA = String.format(java.util.Locale.US, "%06x",
                    host.customSchemeColorA() & 0xFFFFFF);
            String hexB = String.format(java.util.Locale.US, "%06x",
                    host.customSchemeColorB() & 0xFFFFFF);
            View rowA = customColorRow(c, p, "COLOR A", hexA, hex ->
                    host.setCustomSchemeColors(0xFF000000 | Integer.parseInt(hex, 16),
                            host.customSchemeColorB()));
            View rowB = customColorRow(c, p, "COLOR B", hexB, hex ->
                    host.setCustomSchemeColors(host.customSchemeColorA(),
                            0xFF000000 | Integer.parseInt(hex, 16)));
            LinearLayout.LayoutParams lp = wrap(c);
            lp.topMargin = Ui.dp(c, 6);
            grid.addView(rowA, lp);
            grid.addView(rowB, wrap(c));
        }
        return grid;
    }

    /** One editable seed colour of the Custom scheme: label + swatch/picker. */
    private static View customColorRow(Context c, Palette p, String label, String hex,
                                       LedScreen.ScreenHostCallback onPick) {
        LinearLayout r = Ui.row(c);
        r.setGravity(android.view.Gravity.CENTER_VERTICAL);
        TextView t = Ui.caps(c, Ui.eyebrow(c), p.textDim);
        t.setText(label);
        t.setMinWidth(Ui.dp(c, 62));
        r.addView(t);
        View swatch = new LedScreen.Swatches(c, p, label, hex, onPick);
        r.addView(swatch, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        return r;
    }

    private static TextView sectionLabel(Context c, Palette p, String text) {
        TextView t = Ui.caps(c, Ui.eyebrow(c), p.primary);
        t.setLetterSpacing(0.16f);
        t.setText(text);
        t.setPadding(0, Ui.dp(c, Ui.S5), 0, Ui.dp(c, Ui.S2));
        return t;
    }

    /**
     * A section heading in the scrolling body. It keeps natural height: inside a
     * ScrollView the child is measured with an unspecified height, and a height-0
     * weighted view there measures to nothing (the heading vanishes).
     */
    private static TextView sectionGap(Context c, Palette p, String text) {
        return sectionLabel(c, p, text);
    }

    private static TextView actionButton(Context c, Palette p, String text, int color) {
        TextView t = Ui.label(c, Ui.body(c), color);
        t.setTypeface(Ui.bold());
        t.setText(text);
        t.setGravity(android.view.Gravity.CENTER);
        t.setPadding(Ui.dp(c, 14), Ui.dp(c, 11), Ui.dp(c, 14), Ui.dp(c, 11));
        t.setClickable(true);
        t.setFocusable(true);
        GradientDrawable d = Ui.rounded(c, Palette.alpha(color, p.dark ? 0.18f : 0.12f), 99f);
        d.setStroke(Math.max(1, Ui.dp(c, 1)), Palette.alpha(color, 0.45f));
        t.setBackground(d);
        return t;
    }

    private void confirmResetMpg(Context c) {
        new AlertDialog.Builder(c)
                .setTitle("Clear MPG totals?")
                .setMessage("Clears the stored average MPG and range totals.")
                .setPositiveButton("Clear", (d, w) -> resetMpg())
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void resetMpg() {
        new Thread(() -> {
            try {
                org.json.JSONObject r = host.pi().resetMpg();
                boolean ok = r.optBoolean("success");
                String msg = ok ? "MPG totals cleared"
                        : r.optString("message", r.optString("error", "Rejected"));
                panel.post(() -> host.toast(msg, !ok));
            } catch (Exception e) {
                panel.post(() -> host.toast("Could not reach the Pi", true));
            }
            host.refreshNow();
        }).start();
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

    /** Posts one setting update off the UI thread. */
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

    @Override
    public void applyStatus(org.json.JSONObject status) {
        org.json.JSONObject s = status.optJSONObject("settings");
        if (s == null) {
            return;
        }
        brightness.setValue(s.optInt("brightness", 80));
        volume.setValue(s.optInt("volume", 70));
        shiftRpm.setValue(s.optInt("shift_rpm", 6500));
        redlineRpm.setValue(s.optInt("redline_rpm", 7200));
        tireLow.setValue((int) Math.round(s.optDouble("tire_low_psi", 28)));
        tireHigh.setValue((int) Math.round(s.optDouble("tire_high_psi", 36)));
        coolantWarn.setValue(s.optInt("coolant_warn_f", 220));
        clutchMode.select(s.optInt("clutch_display_mode", 0));
        if (overviewMode != null) {
            overviewMode.select(s.optInt("overview_follow_scheme", 0));
        }
        useMph.setOn(s.optBoolean("use_mph", true));
        demoMode.setOn(s.optBoolean("demo_mode", false));
        if (ledSummary != null) {
            int seq = s.optInt("led_sequence", 1);
            String pattern = LedScreen.SEQ_NAMES[Math.max(0, Math.min(seq, 4) - 1)];
            // The strip's own health lives in the telemetry block, not here, so the
            // summary only claims what the Pi settings actually say.
            String on = s.optInt("led_enabled", 1) != 0 ? "on" : "off";
            ledSummary.setText("LED strip: " + pattern + " \u00b7 " + on + " \u203a");
        }
    }
}
