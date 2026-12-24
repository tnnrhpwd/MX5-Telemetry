package com.mx5.remote;

import android.content.Context;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;

/** The big dial, plus the numbers that go with it. */
public class RpmScreen extends Screen {

    private Host host;
    private GaugeView gauge;
    private Ui.Stat gear, speed, shift, redline;
    private Ui.Bar throttle, brake;
    private Ui.Panel panel;
    private Palette palette;

    @Override
    public String title() {
        return "RPM / Speed";
    }

    @Override
    public String shortTitle() {
        return "RPM";
    }

    @Override
    public String eyebrow() {
        return "Drive";
    }

    @Override
    public int piScreen() {
        return 1;
    }

    @Override
    public View build(Context c, Palette p, Host h) {
        host = h;
        palette = p;
        panel = new Ui.Panel(c, p, "DRIVE", "RPM / Speed", p.accent);

        gauge = new GaugeView(c);
        gauge.setColors(p.text, p.textDim, p.track, p.accent);
        throttle = new Ui.Bar(c, p, "Throttle", p.primary);
        // Brake is a pedal switch on this car, not a travel sensor, so it reads as
        // ON/OFF. Drawing it as a proportional bar made a working switch look like a
        // broken gauge, because the only two states were empty and full.
        brake = new Ui.Bar(c, p, "Brake", p.alert);
        gear = new Ui.Stat(c, p, "GEAR", "");
        speed = new Ui.Stat(c, p, "SPEED", "mph");
        shift = new Ui.Stat(c, p, "SHIFT AT", "rpm");
        redline = new Ui.Stat(c, p, "REDLINE", "rpm");

        if (Screen.isNarrow(c)) {
            // Phone: the dial owns a glass hero card, the four readouts become a 2x2
            // grid, and the pedals sit in their own card underneath.
            LinearLayout page = Ui.column(c);
            LinearLayout hero = Ui.glassBox(c, p, 22f);
            hero.addView(gauge, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, Ui.dp(c, 286)));
            page.addView(hero, Ui.stack(c, 3));

            page.addView(grid(c, speed, gear, shift, redline), Ui.stack(c, 0));

            LinearLayout pedalCard = Ui.glassBox(c, p, 18f);
            LinearLayout bars = Ui.row(c);
            LinearLayout.LayoutParams blp = new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            blp.rightMargin = Ui.dp(c, Ui.S4);
            bars.addView(throttle, blp);
            LinearLayout.LayoutParams brp = new LinearLayout.LayoutParams(0,
                    ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
            brp.leftMargin = Ui.dp(c, Ui.S4);
            bars.addView(brake, brp);
            pedalCard.addView(bars);
            page.addView(pedalCard, Ui.stack(c, 3));

            panel.body.addView(page, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
            return panel;
        }

        LinearLayout body = Ui.row(c);

        // Car canvas: left is the dial with the pedal bars underneath it; right is the
        // full-height readout column.
        LinearLayout left = Ui.column(c);
        left.addView(gauge, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));

        LinearLayout bars = Ui.row(c);
        bars.addView(throttle, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        bars.addView(brake, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        left.addView(bars, Ui.stack(c, 3));
        body.addView(left, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.MATCH_PARENT, 1f));

        LinearLayout side = Ui.column(c);
        side.addView(gear, Ui.stackFill(c, 3));
        side.addView(speed, Ui.stackFill(c, 3));
        side.addView(shift, Ui.stackFill(c, 3));
        side.addView(redline, Ui.stackFill(c, 3));
        body.addView(side, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.MATCH_PARENT, 0.55f));

        panel.body.addView(body, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        return panel;
    }

    @Override
    public void bind(Telemetry t) {
        boolean mph = host == null || host.useMph();
        float shiftAt = 6500f;
        float redlineAt = 7200f;

        gauge.setCaption("RPM", "x1000");
        gauge.setValue(t.rpm, shiftAt, redlineAt);

        gear.set(t.gearText(), OverviewScreen.gearColor(t));
        gear.setUnit(t.gearEstimated ? "est" : "");

        speed.set(String.valueOf(t.speedForDisplay(mph)));
        speed.setUnit(mph ? "mph" : "km/h");
        shift.set("6500");
        redline.set("7200");
        throttle.set(t.throttlePercent / 100f, t.throttlePercent + "%");

        boolean braking = t.brakePercent > 50;
        brake.set(braking ? 1f : 0f, braking ? "ON" : "OFF",
                braking ? palette.alert : palette.textDim);
    }
}
