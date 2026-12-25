package com.mx5.remote;

import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

/**
 * The view toolkit the whole car UI is built from.
 *
 * Two rules from the webapp's frontend standard drive nearly every choice here:
 *
 *   - **Tone before border.** Surfaces separate by being different tones of the same
 *     family, never by a hairline drawn round them. A page of outlined boxes reads as
 *     a spreadsheet; a page of tones reads as a product.
 *   - **A real type scale.** Six sizes with fixed jobs, rather than every call site
 *     picking its own. The eyebrow and caption sizes carry letter spacing so they read
 *     as labels rather than as small text.
 *
 * Everything is built in code because almost every color is derived from the runtime
 * palette, so a theme or scheme change simply rebuilds the screen.
 *
 * Note on sizing: unlike the webapp there is no `--nav-size` unit here, and that is
 * deliberate. Android's dp and sp already resolve against the panel's real density, so
 * dp IS the portable unit; re-scaling it by canvas size would make the same text land
 * at different physical sizes on an 800x480 head unit and a 1080p one.
 */
public final class Ui {

    private Ui() {
    }

    // ---------------------------------------------------------------- type scale

    /** Screen and shell titles. */
    public static final float TYPE_DISPLAY = 19f;
    /** Panel titles. */
    public static final float TYPE_TITLE = 13f;
    /** The number a tile exists to show. */
    public static final float TYPE_VALUE = 25f;
    /** Body copy and control labels. */
    public static final float TYPE_BODY = 11f;
    /** Secondary labels, bar values. */
    public static final float TYPE_LABEL = 10f;
    /** Uppercase micro-labels: eyebrows, tiles, pills. */
    public static final float TYPE_EYEBROW = 8f;

    /** Letter spacing for the uppercase micro-labels. */
    public static final float TRACK_CAPS = 0.12f;

    /**
     * Phone type scale. The parked phone is the primary surface: give the editorial
     * masthead and the big readouts room to breathe. The car canvas keeps the compact
     * scale above because its height is fixed at 367dp.
     */
    public static final float PHONE_TYPE_DISPLAY = 30f;
    public static final float PHONE_TYPE_TITLE = 18f;
    public static final float PHONE_TYPE_VALUE = 34f;
    public static final float PHONE_TYPE_BODY = 13f;
    public static final float PHONE_TYPE_LABEL = 11f;
    public static final float PHONE_TYPE_EYEBROW = 9f;

    /** Responsive type helpers: phone scale in portrait, compact car scale otherwise. */
    public static float display(Context c) {
        return Screen.isNarrow(c) ? PHONE_TYPE_DISPLAY : TYPE_DISPLAY;
    }

    public static float title(Context c) {
        return Screen.isNarrow(c) ? PHONE_TYPE_TITLE : TYPE_TITLE;
    }

    public static float value(Context c) {
        return Screen.isNarrow(c) ? PHONE_TYPE_VALUE : TYPE_VALUE;
    }

    public static float body(Context c) {
        return Screen.isNarrow(c) ? PHONE_TYPE_BODY : TYPE_BODY;
    }

    public static float labelSize(Context c) {
        return Screen.isNarrow(c) ? PHONE_TYPE_LABEL : TYPE_LABEL;
    }

    public static float eyebrow(Context c) {
        return Screen.isNarrow(c) ? PHONE_TYPE_EYEBROW : TYPE_EYEBROW;
    }

    // -------------------------------------------------------------- spacing scale

    public static final int S1 = 2;
    public static final int S2 = 4;
    public static final int S3 = 6;
    public static final int S4 = 8;
    public static final int S5 = 12;
    public static final int S6 = 16;
    public static final int S7 = 20;

    // ------------------------------------------------------------------ primitives

    public static int dp(Context c, float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v,
                c.getResources().getDisplayMetrics()));
    }

    public static GradientDrawable rounded(Context c, int color, float radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.RECTANGLE);
        d.setColor(color);
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    /**
     * Translucent glass pane used behind a wide panel. The ambient ground moves behind
     * it, so the pane is alpha-blended rather than a solid slab.
     */
    public static GradientDrawable glassPanel(Context c, Palette p, float radiusDp) {
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{p.glassTop(), p.glassLow()});
        d.setCornerRadius(dp(c, radiusDp));
        d.setStroke(Math.max(1, dp(c, 1)), p.glassEdge());
        return d;
    }

    /** Translucent glass tile: the surface a readout or control sits on. */
    public static GradientDrawable glassCard(Context c, Palette p, float radiusDp) {
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{p.tileTop(), p.tileLow()});
        d.setCornerRadius(dp(c, radiusDp));
        d.setStroke(Math.max(1, dp(c, 1)), p.tileEdge());
        return d;
    }

    /** The two-hue accent gradient: masthead rule, primary actions, progress fills. */
    public static GradientDrawable accentGradient(Context c, Palette p, float radiusDp) {
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,
                new int[]{p.accent, p.primary});
        d.setCornerRadius(dp(c, radiusDp));
        return d;
    }

    /** A glass card container for a hero widget (the dial, the g-force pad, a control group). */
    public static LinearLayout glassBox(Context c, Palette p, float radiusDp) {
        LinearLayout box = column(c);
        box.setBackground(glassCard(c, p, radiusDp));
        box.setPadding(dp(c, S5), dp(c, S5), dp(c, S5), dp(c, S5));
        box.setElevation(dp(c, 2));
        return box;
    }

    /** A one-line accent rule, for the masthead and panel headings. */
    public static View accentRule(Context c, Palette p, int widthDp, int heightDp) {
        View v = new View(c);
        v.setBackground(accentGradient(c, p, 99f));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(c, widthDp), dp(c, heightDp));
        lp.topMargin = dp(c, 4);
        v.setLayoutParams(lp);
        return v;
    }

    /** A progress fill: the semantic color with a subtle bright end for depth. */
    public static GradientDrawable barGradient(Context c, int color) {
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,
                new int[]{color, Palette.lift(color, 0.28f)});
        d.setCornerRadius(dp(c, 99));
        return d;
    }

    /** The soft scheme-tinted wash at the top of a wide panel. */
    public static GradientDrawable headerBg(Context c, Palette p, int accentColor, float radiusDp,
                                            boolean topOnly) {
        int top = Palette.mix(p.panel, accentColor, p.dark ? 0.24f : 0.12f);
        int low = Palette.mix(p.panel, p.dark ? p.page : 0xFFFFFFFF, p.dark ? 0.12f : 0.02f);
        GradientDrawable d = new GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT,
                new int[]{Palette.alpha(top, p.dark ? 0.88f : 0.94f),
                        Palette.alpha(low, p.dark ? 0.78f : 0.88f)});
        float r = dp(c, radiusDp);
        if (topOnly) {
            d.setCornerRadii(new float[]{r, r, r, r, 0, 0, 0, 0});
        } else {
            d.setCornerRadius(r);
        }
        return d;
    }

    /**
     * A rounded background that answers a touch.
     *
     * The platform's own RippleDrawable, so this costs no dependency. A control that shows
     * nothing on press reads as broken, and this app is mostly tapped at arm's length.
     */
    public static RippleDrawable ripple(Context c, int rippleColor, int fillColor, float radiusDp) {
        return new RippleDrawable(ColorStateList.valueOf(rippleColor),
                rounded(c, fillColor, radiusDp), null);
    }

    /** The press haze: the accent held back to a film, so it reads on either theme. */
    public static int haze(int color) {
        return (color & 0x00FFFFFF) | 0x33000000;
    }

    public static GradientDrawable roundedTop(Context c, int color, float radiusDp) {
        GradientDrawable d = new GradientDrawable();
        d.setShape(GradientDrawable.RECTANGLE);
        d.setColor(color);
        float r = dp(c, radiusDp);
        d.setCornerRadii(new float[]{r, r, r, r, 0, 0, 0, 0});
        return d;
    }

    /**
     * Tabular figures. Without this a live number changes width as its digits change,
     * so a speed readout visibly jitters every update. It is the single cheapest thing
     * that makes a dashboard look considered.
     */
    public static TextView tnum(TextView t) {
        t.setFontFeatureSettings("tnum");
        return t;
    }

    public static TextView label(Context c, float sp, int color) {
        TextView t = new TextView(c);
        t.setTextSize(sp);
        t.setTextColor(color);
        t.setIncludeFontPadding(false);
        return t;
    }

    /** An uppercase, letter-spaced micro-label. */
    public static TextView caps(Context c, float sp, int color) {
        TextView t = label(c, sp, color);
        t.setAllCaps(true);
        t.setLetterSpacing(TRACK_CAPS);
        t.setSingleLine(true);
        return t;
    }

    public static LinearLayout column(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.VERTICAL);
        return l;
    }

    public static LinearLayout row(Context c) {
        LinearLayout l = new LinearLayout(c);
        l.setOrientation(LinearLayout.HORIZONTAL);
        l.setGravity(Gravity.CENTER_VERTICAL);
        return l;
    }

    /** A horizontal spacer that eats the leftover width. */
    public static View gap(Context c) {
        View v = new View(c);
        v.setLayoutParams(new LinearLayout.LayoutParams(0, 1, 1f));
        return v;
    }

    /** A tone-change separator. Use sparingly; prefer surface tones. */
    public static View hairline(Context c, int color) {
        View v = new View(c);
        v.setBackgroundColor(color);
        v.setLayoutParams(lp(ViewGroup.LayoutParams.MATCH_PARENT, Math.max(1, dp(c, 1))));
        return v;
    }

    public static LinearLayout.LayoutParams lp(int w, int h) {
        return new LinearLayout.LayoutParams(w, h);
    }

    public static LinearLayout.LayoutParams wex(float weight, int h) {
        return new LinearLayout.LayoutParams(0, h, weight);
    }

    public static Typeface bold() {
        return Typeface.create(Typeface.DEFAULT, Typeface.BOLD);
    }

    // ---------------------------------------------------------------- layout params

    // Split by axis on purpose. A LinearLayout only divides space by weight along its
    // OWN orientation, so the two directions need opposite treatment and naming them
    // apart stops the two being confused: cell() is a child of a row, stack() is a
    // child of a column. Set the wrong axis to zero and the view vanishes entirely.

    /** A cell in a horizontal row: an equal share of the width, natural height. */
    public static LinearLayout.LayoutParams cell(Context c, int marginDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        p.setMargins(dp(c, marginDp), dp(c, marginDp), dp(c, marginDp), dp(c, marginDp));
        return p;
    }

    /** A cell that also fills the height of its row. */
    public static LinearLayout.LayoutParams cellFill(Context c, int marginDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.MATCH_PARENT, 1f);
        p.setMargins(dp(c, marginDp), dp(c, marginDp), dp(c, marginDp), dp(c, marginDp));
        return p;
    }

    /** An item stacked in a vertical column: full width, natural height. */
    public static LinearLayout.LayoutParams stack(Context c, int marginDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.setMargins(dp(c, marginDp), dp(c, marginDp), dp(c, marginDp), dp(c, marginDp));
        return p;
    }

    /**
     * A stack item that also claims an equal share of the column's leftover height.
     *
     * A column of natural-height tiles in a tall panel stacks them all at the top and
     * leaves the rest empty, which reads as an unfinished screen rather than as spacing.
     * Weighting them spreads the tiles down the column and makes each one a card.
     */
    public static LinearLayout.LayoutParams stackFill(Context c, int marginDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        p.setMargins(dp(c, marginDp), dp(c, marginDp), dp(c, marginDp), dp(c, marginDp));
        return p;
    }

    /** Fills the leftover height of a vertical parent. */
    public static LinearLayout.LayoutParams fillHeight() {
        return new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
    }

    /** Fills the leftover width of a horizontal parent. */
    public static LinearLayout.LayoutParams fillWidth() {
        return new LinearLayout.LayoutParams(
                0, ViewGroup.LayoutParams.MATCH_PARENT, 1f);
    }

    public static LinearLayout.LayoutParams withTop(Context c, int topDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        p.topMargin = dp(c, topDp);
        return p;
    }

    // ---------------------------------------------------------------------- parts

    /**
     * A titled surface. The head is an accent wash, so each panel announces its own
     * color and the eye can find a panel without reading it.
     */
    public static class Panel extends LinearLayout {

        public final LinearLayout body;
        private final LinearLayout head;
        private ScrollView scroller;
        private final Palette palette;
        private final TextView eyebrow;
        private final TextView title;
        private int accent;

        public Panel(Context c, Palette p, String eyebrowText, String titleText, int accentColor) {
            super(c);
            accent = accentColor;
            palette = p;
            setOrientation(VERTICAL);
            boolean phone = Screen.isNarrow(c);
            float radius = phone ? 22f : 16f;

            // On the phone the screen itself is the pane: the masthead already names the
            // page, so the content floats directly on the ambient ground as glass cards.
            // On the car canvas the panel stays a pane with its own heading.
            if (!phone) {
                setBackground(glassPanel(c, p, radius));
                setElevation(dp(c, 3));
            } else {
                setBackgroundColor(0x00000000);
            }

            head = row(c);
            head.setBackground(headerBg(c, p, accentColor, radius, !phone));
            head.setPadding(dp(c, phone ? 0 : S5), dp(c, phone ? 0 : S4),
                    dp(c, phone ? 0 : S5), dp(c, phone ? 0 : S4));

            LinearLayout titles = column(c);
            eyebrow = caps(c, eyebrow(c), p.textDim);
            eyebrow.setText(eyebrowText);
            title = label(c, title(c), p.text);
            title.setTypeface(bold());
            title.setText(titleText);
            titles.addView(eyebrow);
            titles.addView(title);
            if (!phone) {
                titles.addView(accentRule(c, p, 28, 2));
            }
            head.addView(titles, wex(1f, ViewGroup.LayoutParams.WRAP_CONTENT));
            if (!phone) {
                addView(head, lp(ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
            }

            body = column(c);
            int pad = phone ? 0 : dp(c, S5);
            body.setPadding(pad, pad, pad, pad);
            addView(body, fillHeight());
        }

        /**
         * Put the body inside a ScrollView, for pages whose content is taller than the
         * 367dp car panel. The child is measured with an unspecified height there, so
         * weighted 0-height children collapse: pages using this must give their content
         * natural height (wrap_content, or wrap_content plus weight for fillers).
         */
        public void setBodyScrolls(boolean scroll) {
            if (!scroll || scroller != null) {
                return;
            }
            removeView(body);
            scroller = new ScrollView(getContext());
            scroller.setFillViewport(false);
            scroller.setOverScrollMode(View.OVER_SCROLL_IF_CONTENT_SCROLLS);
            scroller.addView(body, new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));
            addView(scroller, fillHeight());
        }

        public void setTitle(String text) {
            title.setText(text);
        }

        public void setEyebrow(String text) {
            eyebrow.setText(text);
        }

        /**
         * Recolours the head and its title. A panel that reports status has to be able to
         * change its mind: an orange head announcing "all clear" reads as a warning.
         */
        public void setAccent(int accentColor) {
            accent = accentColor;
            title.setTextColor(palette.text);
            Context c = getContext();
            boolean phone = Screen.isNarrow(c);
            head.setBackground(headerBg(c, palette, accentColor, phone ? 22f : 16f, !phone));
        }

        public int accent() {
            return accent;
        }
    }

    /**
     * A big number with a caption. The caption sits above and the value below, because
     * the value is the thing being glanced at and should own the strong position.
     */
    public static class Stat extends LinearLayout {

        /** Severity of a value, for coloring it from the palette. */
        public static final int OK = 0, CAUTION = 1, FAULT = 2;

        private final Context ctx;
        private final Palette palette;
        private final TextView value;
        private final TextView unit;
        private final TextView caption;
        private int normalColor;
        private final int cautionColor;
        private final int faultColor;
        private boolean statusMode;

        public Stat(Context c, Palette p, String captionText, String unitText) {
            super(c);
            ctx = c;
            palette = p;
            setOrientation(VERTICAL);
            // Centers the caption and value as a block, so a tile that has been given
            // extra height reads as a card rather than as text stuck to the top.
            setGravity(Gravity.CENTER_VERTICAL);
            boolean phone = Screen.isNarrow(c);
            setBackground(glassCard(c, p, phone ? 16f : 10f));
            setPadding(dp(c, phone ? 14 : 9), dp(c, phone ? 12 : 7),
                    dp(c, phone ? 14 : 9), dp(c, phone ? 12 : 7));
            if (phone) {
                setElevation(dp(c, 1));
            }
            normalColor = p.text;
            cautionColor = p.warn;
            faultColor = p.bad;

            caption = caps(c, eyebrow(c), p.textDim);
            caption.setText(captionText);

            LinearLayout valueRow = row(c);
            valueRow.setGravity(Gravity.BOTTOM);
            value = tnum(label(c, value(c), p.text));
            value.setTypeface(bold());
            value.setLetterSpacing(-0.02f);
            unit = label(c, labelSize(c), p.textDim);
            unit.setText(unitText);
            LinearLayout.LayoutParams up = lp(ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            up.leftMargin = dp(c, 4);
            up.bottomMargin = dp(c, phone ? 5 : 4);
            valueRow.addView(value);
            valueRow.addView(unit, up);

            LinearLayout.LayoutParams vp = lp(ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT);
            vp.topMargin = dp(c, phone ? 3 : 1);
            addView(caption);
            addView(valueRow, vp);
        }

        /**
         * Make this tile a status readout (UP, OK, OFF, LINKED...) rather than a
         * measurement. The label becomes the loud element and the state becomes a small
         * tinted pill underneath it: a dashboard full of giant "OK"s made the thing being
         * reported look like a footnote.
         */
        public Stat asStatus() {
            statusMode = true;
            boolean phone = Screen.isNarrow(ctx);
            caption.setTextSize(phone ? 15f : 11f);
            caption.setLetterSpacing(0.07f);
            caption.setTypeface(bold());
            caption.setTextColor(palette.text);
            caption.setEllipsize(android.text.TextUtils.TruncateAt.END);
            value.setTextSize(body(ctx));
            value.setLetterSpacing(0.06f);
            value.setAllCaps(true);
            value.setPadding(dp(ctx, 8), dp(ctx, 3), dp(ctx, 8), dp(ctx, 3));
            unit.setVisibility(GONE);
            applyStatusPill(normalColor);
            return this;
        }

        private void applyStatusPill(int color) {
            if (!statusMode) {
                return;
            }
            GradientDrawable d = rounded(ctx,
                    Palette.alpha(color, palette.dark ? 0.20f : 0.12f), 99f);
            d.setStroke(Math.max(1, dp(ctx, 1)), Palette.alpha(color, 0.42f));
            value.setBackground(d);
            value.setTextColor(color);
            value.setTypeface(bold());
        }

        /**
         * Recolour the normal (OK / plain reading) value. The Overview's "follow the
         * colour scheme" mode uses this to paint routine numbers from the scheme while
         * caution and fault colours stay semantic. Call before/with the next bind.
         */
        public void setNormalColor(int color) {
            normalColor = color;
        }

        public void set(String text) {
            value.setText(text);
            applyStatusPill(normalColor);
            if (!statusMode) {
                value.setTextColor(normalColor);
            }
        }

        public void set(String text, int color) {
            value.setText(text);
            applyStatusPill(color);
            if (!statusMode) {
                value.setTextColor(color);
            }
        }

        /**
         * Sets the value and colors it by severity, drawing the colors from the palette.
         * A value colored with a hardcoded white is legible on the dark theme and
         * invisible on the light one, so severity rather than color is what callers say.
         */
        public void setLevel(String text, int severity) {
            int color = severity == FAULT ? faultColor
                    : severity == CAUTION ? cautionColor : normalColor;
            value.setText(text);
            applyStatusPill(color);
            if (!statusMode) {
                value.setTextColor(color);
            }
        }

        public void setUnit(String text) {
            if (statusMode) {
                return;
            }
            unit.setText(text);
        }
    }

    /** A label, a number and a bar. Used for anything with a 0..1 range. */
    public static class Bar extends LinearLayout {

        private final TextView value;
        private final View fill;
        private final View rest;
        private final Context ctx;
        private final int baseColor;

        public Bar(Context c, Palette p, String labelText, int color) {
            super(c);
            ctx = c;
            baseColor = color;
            setOrientation(VERTICAL);

            LinearLayout head = row(c);
            TextView label = label(c, labelSize(c), p.textDim);
            label.setText(labelText);
            value = tnum(label(c, labelSize(c), color));
            value.setTypeface(bold());
            head.addView(label);
            head.addView(gap(c));
            head.addView(value);
            addView(head, lp(ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT));

            // The fill and the remainder are sibling weights, so setting a value is
            // two LayoutParams writes and never touches the view tree.
            LinearLayout track = row(c);
            track.setBackground(rounded(c, Palette.alpha(p.track, p.dark ? 0.78f : 0.90f), 99f));
            fill = new View(c);
            fill.setBackground(barGradient(c, color));
            rest = new View(c);
            track.addView(fill, wex(1f, ViewGroup.LayoutParams.MATCH_PARENT));
            track.addView(rest, wex(9f, ViewGroup.LayoutParams.MATCH_PARENT));
            LinearLayout.LayoutParams tp = lp(ViewGroup.LayoutParams.MATCH_PARENT,
                    dp(c, Screen.isNarrow(c) ? 10 : 8));
            tp.topMargin = dp(c, 6);
            addView(track, tp);

            set(0f, "");
        }

        public void set(float fraction, String valueText) {
            set(fraction, valueText, baseColor);
        }

        public void set(float fraction, String valueText, int color) {
            float f = Math.max(0f, Math.min(1f, fraction));
            int weight = Math.max(1, Math.round(f * 100f));
            fill.setBackground(barGradient(ctx, color));
            fill.setLayoutParams(wex(weight, ViewGroup.LayoutParams.MATCH_PARENT));
            rest.setLayoutParams(wex(Math.max(1, 100 - weight),
                    ViewGroup.LayoutParams.MATCH_PARENT));
            value.setTextColor(color);
            value.setText(valueText);
        }
    }

    /** A tap target that reads as on or off. */
    public static class Pill extends TextView {

        private final Palette palette;
        private final int onColor;
        private final Context ctx;
        private boolean on = true;

        public Pill(Context c, Palette p, int color) {
            super(c);
            ctx = c;
            palette = p;
            onColor = color;
            setTextSize(eyebrow(c));
            setTypeface(bold());
            setLetterSpacing(TRACK_CAPS);
            setPadding(dp(c, 14), dp(c, 9), dp(c, 14), dp(c, 9));
            setClickable(true);
            setFocusable(true);
            render();
        }

        public boolean isOn() {
            return on;
        }

        public void setOn(boolean value) {
            on = value;
            render();
        }

        private void render() {
            setText(isOn() ? "ON" : "OFF");
            setTextColor(on ? onColor : palette.textDim);
            if (on) {
                GradientDrawable d = rounded(ctx, palette.washOf(onColor), 99f);
                d.setStroke(Math.max(1, dp(ctx, 1)), Palette.alpha(onColor, 0.45f));
                setBackground(d);
            } else {
                setBackground(rounded(ctx, Palette.alpha(palette.track,
                        palette.dark ? 0.85f : 0.90f), 99f));
            }
        }
    }
}
