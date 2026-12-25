package com.mx5.remote;

import android.content.Context;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;

/** Everything at a glance: the four things you watch while driving, then the rest. */
public class OverviewScreen extends Screen {

    private Host host;
    private Palette palette;
    private boolean followScheme;
    private Ui.Stat speed, rpm, gear, coolant, fuel, range, volts, mpg;
    private Ui.Bar fuelBar;
    private GearRpmView ladder;
    private Ui.Panel panel;

    @Override
    public String title() {
        return "Overview";
    }

    @Override
    public String eyebrow() {
        return "Telemetry";
    }

    @Override
    public int piScreen() {
        return 0;
    }

    @Override
    public View build(Context c, Palette p, Host h) {
        host = h;
        palette = p;
        // Overview colour mode. Default keeps the plain text/severity palette; Follow
        // scheme paints every reading from the scheme's two seeds, RPM and battery at
        // every level included, while hot-coolant warnings keep their semantic colour.
        followScheme = h != null && h.overviewFollowScheme();
        panel = new Ui.Panel(c, p, "TELEMETRY", "Overview", p.accent);

        speed = new Ui.Stat(c, p, "SPEED", "mph");
        rpm = new Ui.Stat(c, p, "RPM", "");
        gear = new Ui.Stat(c, p, "GEAR", "");
        coolant = new Ui.Stat(c, p, "COOLANT", "\u00b0F");
        panel.body.addView(gridFill(c, speed, rpm, gear, coolant));

        fuel = new Ui.Stat(c, p, "FUEL", "%");
        range = new Ui.Stat(c, p, "RANGE", "mi");
        volts = new Ui.Stat(c, p, "BATTERY", "V");
        mpg = new Ui.Stat(c, p, "AVG", "mpg");
        panel.body.addView(gridFill(c, fuel, range, volts, mpg));

        if (followScheme) {
            // Alternate the two seeds so both colours of the scheme are visible, and
            // the eye still separates neighbouring tiles.
            speed.setNormalColor(p.accent);
            rpm.setNormalColor(p.primary);
            gear.setNormalColor(p.accent);
            coolant.setNormalColor(p.primary);
            fuel.setNormalColor(p.primary);
            range.setNormalColor(p.accent);
            volts.setNormalColor(p.primary);
            mpg.setNormalColor(p.accent);
        }

        fuelBar = new Ui.Bar(c, p, "Fuel level", p.primary);
        // The bar is a gauge rather than a readout, so it gets its own band below a
        // hairline. Without the separation it reads as a stray extra row of the grid
        // above it rather than as a different kind of thing.
        panel.body.addView(Ui.hairline(c, p.hairline), hair(c, 8));
        panel.body.addView(fuelBar, topMargin(c, 6));

        // Shift ladder. Its caption earns its keep: six numbers sitting under a row of
        // gear digits are easy to misread as a second set of statistics unless the band
        // says what they are.
        panel.body.addView(Ui.hairline(c, p.hairline), hair(c, 10));

        LinearLayout ladderHead = Ui.row(c);
        TextView ladderLabel = Ui.caps(c, Ui.TYPE_EYEBROW, p.textDim);
        ladderLabel.setText("RPM BY GEAR");
        TextView ladderHint = Ui.label(c, Ui.TYPE_LABEL, p.textDim);
        ladderHint.setText("at this speed");
        ladderHead.addView(ladderLabel);
        ladderHead.addView(Ui.gap(c));
        ladderHead.addView(ladderHint);
        panel.body.addView(ladderHead, topMargin(c, 8));

        ladder = new GearRpmView(c);
        // Follow mode paints every ladder RPM figure with the scheme (bands ignored);
        // Default keeps the sweet-spot green, over-rev red and dim lugging colours.
        ladder.setColors(followScheme ? p.primary : p.text, p.textDim, p.tile, p.accent,
                p.accentWash(), p.good, p.bad);
        if (followScheme) {
            ladder.setFollowRpmColor(p.primary);
        }
        panel.body.addView(ladder, topMargin(c, 4));

        return panel;
    }

    /** A 1dp tone-change separator with a top margin of its own. */
    private static LinearLayout.LayoutParams hair(Context c, int topDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, Math.max(1, Ui.dp(c, 1)));
        p.topMargin = Ui.dp(c, topDp);
        return p;
    }

    private static android.widget.LinearLayout.LayoutParams topMargin(Context c, int dp) {
        android.widget.LinearLayout.LayoutParams p =
                new android.widget.LinearLayout.LayoutParams(
                        android.widget.LinearLayout.LayoutParams.MATCH_PARENT,
                        android.widget.LinearLayout.LayoutParams.WRAP_CONTENT);
        p.topMargin = Ui.dp(c, dp);
        return p;
    }

    @Override
    public void bind(Telemetry t) {
        boolean mph = host == null || host.useMph();
        speed.set(String.valueOf(t.speedForDisplay(mph)));
        speed.setUnit(mph ? "mph" : "km/h");
        // Follow scheme: RPM and battery are the scheme colour whatever their level.
        // Default keeps the redline fault and the low-voltage caution.
        if (followScheme) {
            rpm.set(String.valueOf(t.rpm));
        } else {
            rpm.setLevel(String.valueOf(t.rpm), t.rpm >= 6500 ? Ui.Stat.FAULT : Ui.Stat.OK);
        }

        // One reverse rule for every screen - see Telemetry.isReverse(). It used to be
        // re-implemented here, and the copy that put neutral first is why the in-motion
        // screen could say "N" while the car backed up. Following the scheme replaces
        // the Pi's RPM-band gear colour with the active accent.
        gear.set(t.gearText(), followScheme && palette != null ? palette.accent : gearColor(t));
        gear.setUnit(t.gearEstimated ? "est" : "");

        coolant.setLevel(String.valueOf(t.coolantTempF),
                t.coolantTempF >= 220 ? Ui.Stat.FAULT : Ui.Stat.OK);

        fuel.set(String.valueOf(Math.round(t.fuelLevelPercent)));
        range.set(String.valueOf(t.rangeMiles));
        if (followScheme) {
            volts.set(String.format("%.1f", t.voltage));
        } else {
            volts.setLevel(String.format("%.1f", t.voltage),
                    t.voltage > 0 && t.voltage < 12.0 ? Ui.Stat.CAUTION : Ui.Stat.OK);
        }
        // An EPA placeholder is not a measurement; say so instead of dressing it up.
        // It goes in the unit slot so the 25sp value still fits the Overview tile.
        mpg.set(String.format("%.1f", t.averageMpg));
        mpg.setUnit("estimated".equals(t.averageMpgSource) ? "est" : "mpg");

        fuelBar.set((float) (t.fuelLevelPercent / 100.0), Math.round(t.fuelLevelPercent) + "%");
        // Throttle and brake are gone from this screen: the Pi derives throttle from one
        // guessed byte of an undocumented frame and brake is a switch, so both showed a
        // number that was not a percentage of anything.
        ladder.setValue((float) t.speedFor(mph ? 1 : 0), mph, t.gear, t.isReverse());
    }

    static int gearColor(Telemetry t) {
        switch (t.gearColor == null ? "" : t.gearColor) {
            case "red":
                return 0xFFEF4444;
            case "blue":
                return 0xFF3B82F6;
            case "yellow":
                return 0xFFEAB308;
            case "cyan":
                return 0xFF22D3EE;
            default:
                return 0xFF22C55E;
        }
    }
}
