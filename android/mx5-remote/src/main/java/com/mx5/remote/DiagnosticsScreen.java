package com.mx5.remote;

import android.content.Context;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Warning lamps and stored fault codes. */
public class DiagnosticsScreen extends Screen {

    private Ui.Panel panel;
    private Palette palette;
    private Lamp cel, abs, oil, battery, brake, airbag, door, seatbelt, traction;
    private TextView dtcText;
    private TextView dtcCount;

    @Override
    public String title() {
        return "Diagnostics";
    }

    @Override
    public String shortTitle() {
        return "Diag";
    }

    @Override
    public String eyebrow() {
        return "Faults";
    }

    @Override
    public int piScreen() {
        return 5;
    }

    @Override
    public View build(Context c, Palette p, Host h) {
        palette = p;
        panel = new Ui.Panel(c, p, "FAULTS", "Diagnostics", p.warn);

        cel = new Lamp(c, p, "CHECK ENGINE");
        abs = new Lamp(c, p, "ABS");
        oil = new Lamp(c, p, "OIL");
        battery = new Lamp(c, p, "BATTERY");
        brake = new Lamp(c, p, "BRAKE");
        airbag = new Lamp(c, p, "AIRBAG");
        door = new Lamp(c, p, "DOOR");
        seatbelt = new Lamp(c, p, "SEATBELT");
        traction = new Lamp(c, p, "TRACTION");

        panel.body.addView(gridFill(c, cel, abs, oil));
        panel.body.addView(gridFill(c, battery, brake, airbag));
        panel.body.addView(gridFill(c, door, seatbelt, traction));

        LinearLayout codeHead = Ui.row(c);
        codeHead.setPadding(Ui.dp(c, 3), Ui.dp(c, 3), Ui.dp(c, 3), 0);
        TextView codeLabel = Ui.caps(c, 9f, p.textDim);
        codeLabel.setText("Stored codes");
        dtcCount = Ui.label(c, 12f, p.text);
        dtcCount.setTypeface(Ui.bold());
        codeHead.addView(codeLabel);
        codeHead.addView(Ui.gap(c));
        codeHead.addView(dtcCount);
        panel.body.addView(codeHead);

        dtcText = Ui.label(c, 11f, p.text);
        dtcText.setPadding(Ui.dp(c, 3), Ui.dp(c, 3), Ui.dp(c, 3), 0);
        panel.body.addView(dtcText);

        return panel;
    }

    @Override
    public void bind(Telemetry t) {
        cel.set(t.checkEngine);
        abs.set(t.absWarning);
        oil.set(t.oilWarning);
        battery.set(t.batteryWarning);
        brake.set(t.brakeWarning);
        airbag.set(t.airbagWarning);
        door.set(t.doorAjar);
        seatbelt.set(t.seatbeltWarning);
        traction.set(t.tractionControlActive || t.tractionControlOff);

        dtcCount.setText(t.dtcCount + (t.dtcCount == 1 ? " code" : " codes"));
        dtcCount.setTextColor(t.dtcCount > 0 ? 0xFFEF4444 : 0xFF22C55E);
        dtcText.setText(t.dtcCodes.isEmpty() ? "None reported" : String.join("   ", t.dtcCodes));

        int issues = (t.checkEngine ? 1 : 0) + (t.absWarning ? 1 : 0) + (t.oilWarning ? 1 : 0)
                + (t.batteryWarning ? 1 : 0) + (t.brakeWarning ? 1 : 0) + (t.airbagWarning ? 1 : 0);
        panel.setEyebrow(issues == 0 ? "FAULTS \u00b7 ALL CLEAR" : "FAULTS \u00b7 " + issues + " ACTIVE");
        panel.setAccent(issues == 0 ? palette.good : palette.warn);
    }

    /**
     * A single warning lamp. The lamp name is the primary thing to read; the state is a
     * small quiet pill (OK) that only becomes loud when the lamp is actually on.
     */
    static class Lamp extends LinearLayout {

        private final TextView state;
        private final View dot;
        private final Context ctx;
        private final Palette palette;

        Lamp(Context c, Palette p, String name) {
            super(c);
            ctx = c;
            palette = p;
            boolean phone = Screen.isNarrow(c);
            setOrientation(HORIZONTAL);
            setGravity(Gravity.CENTER_VERTICAL);
            setPadding(Ui.dp(c, phone ? 14 : 9), Ui.dp(c, phone ? 10 : 6),
                    Ui.dp(c, phone ? 12 : 8), Ui.dp(c, phone ? 10 : 6));

            dot = new View(c);
            int dotSize = Ui.dp(c, phone ? 10 : 8);
            LinearLayout.LayoutParams dlp = new LinearLayout.LayoutParams(dotSize, dotSize);
            dlp.rightMargin = Ui.dp(c, phone ? 11 : 7);
            addView(dot, dlp);

            LinearLayout texts = Ui.column(c);
            TextView label = Ui.label(c, phone ? 14f : 10.5f, p.text);
            label.setTypeface(Ui.bold());
            label.setText(name);
            label.setLetterSpacing(0.03f);
            label.setSingleLine(true);
            label.setEllipsize(android.text.TextUtils.TruncateAt.END);
            texts.addView(label);

            state = Ui.caps(c, Ui.eyebrow(c), p.textDim);
            state.setTextSize(Ui.eyebrow(c));
            state.setLetterSpacing(0.12f);
            LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            sp.topMargin = Ui.dp(c, 3);
            texts.addView(state, sp);
            addView(texts, new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            set(false);
        }

        void set(boolean bad) {
            state.setText(bad ? "ON" : "OK");
            int quiet = Palette.mix(palette.good, palette.textDim, palette.dark ? 0.35f : 0.25f);
            state.setTextColor(bad ? palette.bad : quiet);
            state.setTypeface(bad ? Ui.bold() : null);
            dot.setBackground(Ui.rounded(ctx, bad ? palette.bad : quiet, 99f));
            if (bad) {
                android.graphics.drawable.GradientDrawable d = Ui.rounded(ctx,
                        Palette.alpha(palette.bad, palette.dark ? 0.24f : 0.14f), 14f);
                d.setStroke(Math.max(1, Ui.dp(ctx, 1)), Palette.alpha(palette.bad, 0.55f));
                setBackground(d);
            } else {
                setBackground(Ui.glassCard(ctx, palette, 14f));
            }
        }
    }
}
