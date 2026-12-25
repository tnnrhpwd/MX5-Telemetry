package com.mx5.remote;

import android.Manifest;
import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.drawable.GradientDrawable;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.DisplayMetrics;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.Calendar;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * MX5 Remote on the car screen.
 *
 * Replaces the Pi's HDMI display and covers everything the webapp does. It is a
 * "parked app": filed as a game with the CAR_LAUNCHER category, so Android Auto
 * projects it full screen without it needing Play approval.
 *
 * The shape is a left rail of screens, a content host that swaps between them, and
 * a chase strip at the bottom. A view toolbox builds every tree in code, so a
 * theme or scheme change just rebuilds it.
 *
 * Telemetry is polled rather than pushed. The Pi has a Socket.IO endpoint, but a
 * Socket.IO client for Android is a heavy dependency for a link that is a few
 * hundred microseconds away over the tether, and polling keeps the app entirely on
 * platform classes.
 */
public class MainActivity extends Activity implements Screen.Host {

    private static final String PREFS = "mx5";
    /** Lifecycle only. Link failures log under MX5Link, Bluetooth under MX5Ble. */
    private static final String TAG = "MX5Life";
    private static final int POLL_MS = 250;
    /** Whichever transport was carrying the link when the app last had one. */
    static final String KEY_LAST_TRANSPORT = "last_transport";
    private static final int STATUS_EVERY = 8;
    private static final int ROOF_EVERY = 12;
    /**
     * Fixed height of a vertical rail row, so the rows are uniform and bounded.
     *
     * The car display reports 919x480 at 209dpi, which is about 700x367dp. After the
     * header, the footer and the root padding the middle row is roughly 270dp, and nine
     * rows of 28dp plus a 2dp gap come to exactly 270dp. At the old 32dp row the list
     * needed 324dp, so the last destinations were pushed past the bottom edge, where a
     * LinearLayout does not lay them out at all and they could not be tapped.
     *
     * This is the *preferred* height: {@link #railRowDp()} shrinks it when a tenth
     * destination would otherwise need a scroll to reach.
     */
    private static final int RAIL_ROW_DP = 28;

    /** The middle row's height budget, in dp, after the header and footer. */
    private static final int RAIL_BUDGET_DP = 270;

    /** Never shrink a row below this, or the label stops being a usable target. */
    private static final int RAIL_ROW_MIN_DP = 21;

    /**
     * Extra left margin, in dp, that keeps the app's own left column out from under the
     * head unit's screen-edge chrome.
     *
     * The Pioneer AVH draws a bar of on-screen buttons over the left of the projected
     * image. It belongs to the head unit, not to Android Auto, so the display the phone is
     * handed still starts at x=0 and whatever the app draws in the first ~80dp disappears
     * underneath it - which is the whole left rail of page names. No API reports that bar's
     * width, so the margin is a stored preference: this default, nudged in Settings while
     * looking at the car.
     */
    static final String KEY_EDGE_LEFT_DP = "edge_left_dp";

    /**
     * Default on a car screen. The bar on this AVH covers roughly 80dp, and the first rail
     * label already starts about 19dp in, so 64dp of extra margin clears it with a few dp
     * to spare. Zero on a phone, which has no such bar and no width to give away.
     */
    private static final int EDGE_LEFT_CAR_DP = 64;

    /** Past this the page names are being pushed off the right edge, not cleared of chrome. */
    private static final int EDGE_LEFT_MAX_DP = 160;

    /**
     * What the EDGE chip steps through, in dp.
     *
     * Discrete presets rather than a free drag: the chip is tapped while watching the rail
     * appear from under the bar, and 0 is first so one tap can always undo a bad guess.
     */
    private static final int[] EDGE_PRESETS = {0, 40, 64, 88, 112, 144};

    /** Request code for the one-off Nearby devices prompt. */
    private static final int REQ_BLUETOOTH = 1001;

    /**
     * Shared with the other instance Android Auto may have running, and assigned in
     * onCreate(). Not created here: a second instance must join the existing link rather
     * than open a competing GATT connection, and must not close it when it goes away.
     */
    private PiClient pi;
    private final Handler handler = new Handler(Looper.getMainLooper());
    /** Serialises Bluetooth chain rebuilds so an older reconnect cannot overwrite a newer one. */
    private final ExecutorService btControl = Executors.newSingleThreadExecutor(r -> {
        Thread t = new Thread(r, "pi-bt-control");
        t.setDaemon(true);
        return t;
    });

    /**
     * Where the Bluetooth transports get their device, and why they cannot have one.
     *
     * The transports are handed this rather than reaching into preferences themselves, so
     * that the "why not" message can be built where the Bluetooth state is visible. Built
     * once prefs exists; see onCreate(), and BtDevices.source() for why the in-motion app
     * needs the same thing.
     */
    private BtTransport.DeviceSource btDevices;

    private SharedPreferences prefs;
    private Palette palette;
    private String schemeId = "aurora";
    private boolean dark = true;
    private boolean useMph = true;
    /** Overview page colours: false = default semantic, true = follow the scheme. */
    private boolean overviewFollowScheme = false;
    private boolean narrow;

    private Screen[] screens;
    private Screen screen;
    private int currentIndex;

    private LinearLayout root;
    private LinearLayout rail;
    private FrameLayout contentHost;
    private TextView linkPill, footerLeft, footerRight, themeButton, schemeButton, edgeButton;
    private TextView mastheadTitle, mastheadEyebrow;
    private final List<TextView> railChips = new ArrayList<>();
    private final List<View> railItems = new ArrayList<>();
    private final List<View> railMarkers = new ArrayList<>();

    private volatile boolean alive = true;
    private Thread poller;
    private volatile boolean online;
    private final Telemetry latest = new Telemetry();

    /** Phone-only overlay drawer: the scrim, and the panel that slides under the header. */
    private FrameLayout drawerHost;
    private View drawerScrim, drawerPanel;

    /** The drawer's destination rows, indexed by screen, so "you are here" can be moved. */
    private TextView[] drawerDestViews;

    // What a system bar would tell you. A parked app draws full-bleed, so there is no bar to
    // read the time or the charge from, and no chrome to leave the app with either.
    private BatteryIcon batteryIcon;
    private TextView batteryPct, clockText;
    private Handler clockHandler;
    private BroadcastReceiver batteryReceiver;

    /**
     * The drawer's groups, by screen index.
     *
     * Nine flat destinations is a list; three named groups is a map. The reference project
     * groups its drawer the same way, and it is the one thing a drawer can do that a row of
     * tabs cannot.
     */
    private static final int[][] DRAWER_GROUPS = {
            {0, 1, 2, 3, 4},
            {5, 6},
            {7, 8, 9}
    };
    private static final String[] DRAWER_GROUP_NAMES = {"Live", "Status", "Control"};

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        // A car screen has no system status bar to share with, and on a phone
        // preview that bar would otherwise sit across the title row.
        getWindow().setFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN,
                WindowManager.LayoutParams.FLAG_FULLSCREEN);
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        btDevices = BtDevices.source(this, prefs);

        schemeId = prefs.getString("scheme", "aurora");
        dark = prefs.getBoolean("dark", true);
        useMph = prefs.getBoolean("use_mph", true);
        overviewFollowScheme = prefs.getBoolean("overview_follow_scheme", false);
        Palette.setCustomColors(prefs.getInt("scheme_color_a", Palette.customColorA()),
                prefs.getInt("scheme_color_b", Palette.customColorB()));
        currentIndex = prefs.getInt("screen", 0);

        pi = PiLink.acquire();
        pi.configure(prefs.getString("address", PiClient.DEFAULT_ADDRESS), prefs.getString("token", ""));
        // Only the instance that created the shared client builds the Bluetooth chain. A
        // second instance rebuilding it would drop the transport that is already carrying
        // the link, and leave its GATT connection open but unreachable.
        if (!pi.bluetoothConfigured()) {
            pi.setBluetooth(this, btDevices, prefs.getString("token", ""));
            // Start on the link that worked last time rather than at the head of the chain.
            pi.preferTransport(prefs.getString(KEY_LAST_TRANSPORT, ""));
        }
        requestBluetoothPermission();

        DisplayMetrics dm = getResources().getDisplayMetrics();
        narrow = Math.round(dm.widthPixels / dm.density) < 600;

        screens = new Screen[]{
                new OverviewScreen(),
                new RpmScreen(),
                new TpmsScreen(),
                new EngineScreen(),
                new GForceScreen(),
                new DiagnosticsScreen(),
                new SystemScreen(),
                new RoofScreen(),
                new SettingsScreen(),
                new LedScreen()
        };

        rebuildUi();

        // Tell the Pi which theme is active, so a display that was flashed or has
        // just booted picks it up without waiting for the user to change anything.
        pushThemeToPi();

        if (!narrow) {
            // Only the car. A phone has a system bar with both of these already on it, and a
            // second copy of a clock an inch from the real one is just noise.
            registerBattery();
            startClock();
        }
    }

    // ------------------------------------------------------------------- shell

    private void rebuildUi() {
        palette = Palette.of(schemeId, dark);

        root = Ui.column(this);
        // Transparent: the AmbientBackgroundView behind it paints the animated gradient
        // ground, and the glass panes/tiles let it show through.
        root.setBackgroundColor(0x00000000);
        if (narrow) {
            root.setPadding(Ui.dp(this, Ui.S5), Ui.dp(this, Ui.S5),
                    Ui.dp(this, Ui.S5), Ui.dp(this, Ui.S4));
        } else {
            // The left margin is S4 plus the edge inset: the head unit's own button bar lands on
            // exactly this column, and the row of page names is the first thing it eats.
            root.setPadding(Ui.dp(this, Ui.S4 + edgeInset()), Ui.dp(this, Ui.S3),
                    Ui.dp(this, Ui.S4), Ui.dp(this, Ui.S3));
        }

        root.addView(buildTopBar());

        LinearLayout middle = Ui.row(this);
        middle.setOrientation(narrow ? LinearLayout.VERTICAL : LinearLayout.HORIZONTAL);
        middle.setGravity(Gravity.TOP);

        rail = narrow ? Ui.row(this) : Ui.column(this);
        buildRail();

        contentHost = new FrameLayout(this);

        if (narrow) {
            // No rail and no strip on a phone: the drawer carries navigation, which is what
            // the reference project does and what stops nine destinations being squeezed
            // into a scrolling row where half of them start off-screen.
            middle.addView(contentHost, new LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        } else {
            // Scrollable even though the rows are sized to fit: the header can grow (the
            // link pill gets longer reasons) and any overflow would otherwise put the last
            // destinations off the bottom edge where they cannot be reached at all.
            android.widget.ScrollView railScroll = new android.widget.ScrollView(this);
            railScroll.setFillViewport(true);
            railScroll.setVerticalScrollBarEnabled(false);
            railScroll.setClipToPadding(false);
            railScroll.addView(rail);
            middle.addView(railScroll, new LinearLayout.LayoutParams(
                    Ui.dp(this, 136), ViewGroup.LayoutParams.MATCH_PARENT));
            middle.addView(contentHost, new LinearLayout.LayoutParams(
                    0, ViewGroup.LayoutParams.MATCH_PARENT, 1f));
        }

        root.addView(middle, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        root.addView(buildFooter());

        // Ambient ground first, then the UI, then the phone drawer on top. On the car the
        // rail carries navigation, so there is no drawer layer.
        FrameLayout frame = new FrameLayout(this);
        frame.addView(new AmbientBackgroundView(this, palette), new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        frame.addView(root, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));
        if (narrow) {
            frame.addView(buildDrawer(), new FrameLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT));
        } else {
            // Drop the phone-only views so a build is never holding two shells.
            drawerHost = null;
            drawerScrim = null;
            drawerPanel = null;
            drawerDestViews = null;
        }
        setContentView(frame);
        showScreen(currentIndex, false);
        updateLink();
    }

    // ------------------------------------------------------------------ drawer

    /**
     * The phone's navigation drawer.
     *
     * A dropdown in the header rather than a rail or a strip, grouped so nine screens read
     * as three purposes. Built here rather than from a layout file because the whole shell is
     * built in code, and drawn from the palette so it follows the theme and the scheme like
     * everything else.
     */
    private View buildDrawer() {
        drawerHost = new FrameLayout(this);

        // Tapping anywhere outside closes it, which is what makes a dropdown feel
        // dismissible rather than modal.
        drawerScrim = new View(this);
        drawerScrim.setBackgroundColor(palette.drawerScrim());
        drawerScrim.setOnClickListener(v -> closeDrawer());
        drawerHost.addView(drawerScrim, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT));

        drawerPanel = Ui.column(this);
        LinearLayout panel = (LinearLayout) drawerPanel;
        panel.setBackground(Ui.glassPanel(this, palette, 22f));
        panel.setElevation(Ui.dp(this, 12));
        panel.setPadding(Ui.dp(this, Ui.S4), Ui.dp(this, Ui.S6),
                Ui.dp(this, Ui.S4), Ui.dp(this, Ui.S6));
        // Swallow taps so they do not fall through to the scrim and close the drawer.
        panel.setClickable(true);

        drawerDestViews = new TextView[screens.length];
        for (int g = 0; g < DRAWER_GROUPS.length; g++) {
            TextView group = Ui.caps(this, Ui.eyebrow(this), palette.primary);
            group.setLetterSpacing(0.16f);
            group.setText(DRAWER_GROUP_NAMES[g]);
            group.setPadding(Ui.dp(this, Ui.S3), Ui.dp(this, g == 0 ? Ui.S2 : Ui.S5),
                    Ui.dp(this, Ui.S3), Ui.dp(this, Ui.S2));
            panel.addView(group);

            for (int idx : DRAWER_GROUPS[g]) {
                final int index = idx;
                TextView item = drawerRow(screens[index].title(), palette.text);
                drawerDestViews[index] = item;
                item.setOnClickListener(v -> {
                    closeDrawer();
                    showScreen(index, true);
                });
                panel.addView(item);
            }
        }

        // The display controls live here rather than in the header. That is where the
        // reference project keeps the chrome, and it is what lets the phone header stay a
        // single uncluttered line: a title, the link state, and this button.
        TextView display = Ui.caps(this, Ui.eyebrow(this), palette.primary);
        display.setLetterSpacing(0.16f);
        display.setText("Display");
        display.setPadding(Ui.dp(this, Ui.S3), Ui.dp(this, Ui.S5), Ui.dp(this, Ui.S3), Ui.dp(this, Ui.S2));
        panel.addView(display);

        TextView scheme = drawerRow(
                "Scheme: " + Palette.nameOf(schemeId) + " \u203a",
                palette.accent);
        scheme.setOnClickListener(v -> {
            closeDrawer();
            openScreen(SettingsScreen.class);
        });
        panel.addView(scheme);

        TextView theme = drawerRow(dark ? "Theme: dark" : "Theme: light", palette.accent);
        theme.setOnClickListener(v -> {
            dark = !dark;
            prefs.edit().putBoolean("dark", dark).apply();
            rebuildUi();
            pushThemeToPi();
        });
        panel.addView(theme);

        TextView appGroup = Ui.caps(this, Ui.eyebrow(this), palette.primary);
        appGroup.setLetterSpacing(0.16f);
        appGroup.setText("App");
        appGroup.setPadding(Ui.dp(this, Ui.S3), Ui.dp(this, Ui.S5), Ui.dp(this, Ui.S3), Ui.dp(this, Ui.S2));
        panel.addView(appGroup);

        TextView quit = drawerRow("Exit", palette.bad);
        quit.setOnClickListener(v -> exitApp());
        panel.addView(quit);

        int width = (int) (getResources().getDisplayMetrics().widthPixels * 0.78);
        FrameLayout.LayoutParams pp = new FrameLayout.LayoutParams(
                width, ViewGroup.LayoutParams.WRAP_CONTENT);
        pp.gravity = Gravity.TOP | Gravity.END;
        pp.topMargin = Ui.dp(this, 60);
        pp.rightMargin = Ui.dp(this, Ui.S4);
        drawerHost.addView(panel, pp);

        // GONE rather than INVISIBLE: an invisible view still takes part in layout, and a
        // full-size scrim would then swallow every tap on the page behind it.
        drawerHost.setVisibility(View.GONE);
        return drawerHost;
    }

    /** One row in the drawer. Full width, so the whole line is the target. */
    private TextView drawerRow(String text, int color) {
        TextView row = Ui.label(this, Ui.body(this), color);
        row.setText(text);
        row.setPadding(Ui.dp(this, Ui.S4), Ui.dp(this, Ui.S5),
                Ui.dp(this, Ui.S4), Ui.dp(this, Ui.S5));
        row.setBackground(Ui.ripple(this, Ui.haze(palette.accent), 0x00000000, 12f));
        row.setClickable(true);
        row.setFocusable(true);
        return row;
    }

    /**
     * The hamburger. Three drawn bars rather than a glyph: U+2630 depends on the font the
     * head unit happens to ship, and a missing glyph is a box.
     */
    private View hamburgerButton() {
        LinearLayout b = Ui.column(this);
        b.setGravity(Gravity.CENTER);
        b.setPadding(Ui.dp(this, Ui.S3), Ui.dp(this, Ui.S4),
                Ui.dp(this, Ui.S3), Ui.dp(this, Ui.S4));
        // The bars alone come to about 28dp. A control you tap with a thumb needs to be
        // nearer 48, so the target is padded out even though the glyph stays small.
        b.setMinimumWidth(Ui.dp(this, 46));
        b.setMinimumHeight(Ui.dp(this, 46));
        b.setClickable(true);
        b.setFocusable(true);
        b.setBackground(Ui.ripple(this, Ui.haze(palette.text),
                Palette.alpha(palette.track, palette.dark ? 0.62f : 0.85f), 99f));
        b.setOnClickListener(v -> toggleDrawer());
        for (int i = 0; i < 3; i++) {
            View bar = new View(this);
            bar.setBackground(Ui.rounded(this, palette.text, 99f));
            LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(
                    Ui.dp(this, 16), Ui.dp(this, 2));
            bp.topMargin = Ui.dp(this, i == 0 ? 0 : 3);
            b.addView(bar, bp);
        }
        return b;
    }

    /**
     * Whether the OS is asking for less movement.
     *
     * Android's equivalent of `prefers-reduced-motion`. The standard expects the setting to be
     * honoured rather than treated as a preference, and a head unit that has it off is asking
     * for a still screen.
     */
    private boolean reduceMotion() {
        return android.provider.Settings.Global.getFloat(getContentResolver(),
                android.provider.Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f;
    }

    private void toggleDrawer() {
        if (drawerHost == null) {
            return;
        }
        if (drawerHost.getVisibility() == View.VISIBLE) {
            closeDrawer();
            return;
        }
        boolean still = reduceMotion();
        drawerScrim.setAlpha(still ? 1f : 0f);
        drawerPanel.setAlpha(still ? 1f : 0f);
        drawerPanel.setTranslationY(still ? 0f : -Ui.dp(this, 12));
        drawerHost.setVisibility(View.VISIBLE);
        if (still) {
            return;
        }
        drawerScrim.animate().alpha(1f).setDuration(160).start();
        drawerPanel.animate().alpha(1f).translationY(0f).setDuration(180).start();
    }

    private void closeDrawer() {
        if (drawerHost == null || drawerHost.getVisibility() != View.VISIBLE) {
            return;
        }
        if (reduceMotion()) {
            drawerHost.setVisibility(View.GONE);
            return;
        }
        drawerScrim.animate().alpha(0f).setDuration(140).start();
        drawerPanel.animate().alpha(0f).translationY(-Ui.dp(this, 12)).setDuration(140)
                .withEndAction(() -> drawerHost.setVisibility(View.GONE)).start();
    }

    private View buildTopBar() {
        LinearLayout bar = Ui.row(this);
        bar.setPadding(0, 0, 0, Ui.dp(this, Ui.S4));

        // Editorial masthead: brand eyebrow, the current screen as a big display title,
        // and the two-hue accent rule from the portfolio's page headers.
        LinearLayout brand = Ui.column(this);
        mastheadEyebrow = Ui.caps(this, Ui.eyebrow(this), palette.primary);
        mastheadEyebrow.setLetterSpacing(0.18f);
        mastheadEyebrow.setText("MX5 TELEMETRY");
        mastheadTitle = Ui.label(this, Ui.display(this), palette.text);
        mastheadTitle.setTypeface(Ui.bold());
        mastheadTitle.setLetterSpacing(-0.025f);
        mastheadTitle.setSingleLine(true);
        mastheadTitle.setText(screen != null ? screen.title() : "MX5 Remote");
        brand.addView(mastheadEyebrow);
        LinearLayout.LayoutParams tp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        tp.topMargin = Ui.dp(this, Ui.S1);
        brand.addView(mastheadTitle, tp);
        brand.addView(Ui.accentRule(this, palette, narrow ? 38 : 32, 3));

        linkPill = Ui.caps(this, Ui.eyebrow(this), palette.textDim);
        linkPill.setTypeface(Ui.bold());
        linkPill.setPadding(Ui.dp(this, 11), Ui.dp(this, 6), Ui.dp(this, 11), Ui.dp(this, 6));
        LinearLayout.LayoutParams pillParams = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        pillParams.leftMargin = Ui.dp(this, Ui.S4);
        pillParams.bottomMargin = Ui.dp(this, Ui.S3);

        // Opens the Settings picker with every scheme in one grid; no click-to-cycle.
        schemeButton = topButton("Scheme \u203a");
        schemeButton.setOnClickListener(v -> openScreen(SettingsScreen.class));

        themeButton = topButton(dark ? "Light" : "Dark");
        themeButton.setOnClickListener(v -> {
            dark = !dark;
            prefs.edit().putBoolean("dark", dark).apply();
            rebuildUi();
            pushThemeToPi();
        });

        // The head unit's own button bar is drawn over the left of the projection, so this
        // has to be reachable from every page while the bar is in the way - hence the top
        // bar rather than a settings page the bar itself would cover.
        edgeButton = topButton(edgeLabel());
        edgeButton.setOnClickListener(v -> cycleEdge());

        bar.addView(brand, new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        bar.addView(linkPill, pillParams);
        if (narrow) {
            // Scheme and theme have moved into the drawer; the phone header is the
            // masthead, the link state, and the way in.
            bar.addView(hamburgerButton());
        } else {
            bar.addView(buildStatusChip());
            bar.addView(schemeButton);
            bar.addView(themeButton);
            bar.addView(edgeButton);
            bar.addView(buildExitButton());
        }
        return bar;
    }

    private TextView topButton(String text) {
        TextView b = Ui.caps(this, Ui.eyebrow(this), palette.text);
        b.setText(text);
        b.setPadding(Ui.dp(this, 12), Ui.dp(this, 6), Ui.dp(this, 12), Ui.dp(this, 6));
        b.setClickable(true);
        b.setFocusable(true);
        GradientDrawable d = Ui.rounded(this, Palette.alpha(palette.track,
                palette.dark ? 0.72f : 0.90f), 99f);
        d.setStroke(Math.max(1, Ui.dp(this, 1)), palette.tileEdge());
        b.setBackground(d);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = Ui.dp(this, Ui.S2);
        b.setLayoutParams(lp);
        return b;
    }

    /**
     * Battery and clock, in the corner a system bar would have used.
     *
     * They share one chip because they are one thought, and because a chip reads as an
     * instrument while two loose readouts read as debris.
     */
    private View buildStatusChip() {
        LinearLayout chip = Ui.row(this);
        chip.setGravity(Gravity.CENTER_VERTICAL);
        chip.setPadding(Ui.dp(this, 10), Ui.dp(this, 6), Ui.dp(this, 10), Ui.dp(this, 6));
        chip.setBackground(Ui.rounded(this, palette.track, 99f));

        batteryIcon = new BatteryIcon(this);
        batteryIcon.setColors(palette.track, palette.text, palette.bad, palette.good);
        chip.addView(batteryIcon);

        batteryPct = Ui.caps(this, Ui.TYPE_EYEBROW, palette.textDim);
        batteryPct.setText("--%");
        LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        bp.leftMargin = Ui.dp(this, Ui.S2);
        chip.addView(batteryPct, bp);

        clockText = Ui.label(this, Ui.TYPE_BODY, palette.text);
        clockText.setTypeface(Ui.bold());
        // Tabular figures. Without them the clock's own width changes as the digits change,
        // and on a dashboard a readout that shivers once a minute is the loudest thing there.
        clockText.setFontFeatureSettings("tnum");
        clockText.setText("--:--");
        LinearLayout.LayoutParams cp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        cp.leftMargin = Ui.dp(this, Ui.S4);
        chip.addView(clockText, cp);

        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = Ui.dp(this, Ui.S2);
        chip.setLayoutParams(lp);
        return chip;
    }

    /**
     * The way out.
     *
     * Tinted with the alert color rather than the neutral chip, because it is the one control
     * in this row that is not a cosmetic toggle and should not be mistaken for one. It sits at
     * the far right edge, which is both the conventional place for a close and the easiest
     * target to reach without looking away from the road.
     */
    private TextView buildExitButton() {
        TextView b = Ui.caps(this, Ui.TYPE_EYEBROW, palette.bad);
        b.setText("Exit");
        b.setPadding(Ui.dp(this, 14), Ui.dp(this, 6), Ui.dp(this, 14), Ui.dp(this, 6));
        b.setClickable(true);
        b.setFocusable(true);
        b.setBackground(Ui.ripple(this, Ui.haze(palette.bad), palette.washOf(palette.bad), 99f));
        b.setOnClickListener(v -> exitApp());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        // A wider gap than the other controls: this one should not be one slip away from Theme.
        lp.leftMargin = Ui.dp(this, Ui.S5);
        b.setLayoutParams(lp);
        return b;
    }

    /**
     * Leave the app.
     *
     * finishAffinity rather than finish, so the whole task goes and the head unit gets its own
     * home screen back. There is exactly one activity here, but a partly finished task on
     * Android Auto can leave a blank canvas behind, which looks like a crash.
     */
    private void exitApp() {
        finishAffinity();
    }

    /**
     * Follow the battery from here on.
     *
     * ACTION_BATTERY_CHANGED is sticky, so registering hands us the current value at once and
     * there is deliberately no separate "read it once" path that could disagree with it.
     */
    private void registerBattery() {
        batteryReceiver = new BroadcastReceiver() {
            @Override
            public void onReceive(Context context, Intent intent) {
                int raw = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1);
                int status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                boolean charging = status == BatteryManager.BATTERY_STATUS_CHARGING
                        || status == BatteryManager.BATTERY_STATUS_FULL;
                int pct = (raw < 0 || scale <= 0)
                        ? BatteryIcon.UNKNOWN : Math.round(raw * 100f / scale);

                if (batteryIcon != null) {
                    batteryIcon.setLevel(pct, charging);
                }
                if (batteryPct != null) {
                    batteryPct.setText(pct < 0 ? "--%" : pct + "%");
                }
            }
        };
        IntentFilter filter = new IntentFilter(Intent.ACTION_BATTERY_CHANGED);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(batteryReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(batteryReceiver, filter);
        }
    }

    private void startClock() {
        if (clockHandler != null) {
            return;
        }
        clockHandler = new Handler(Looper.getMainLooper());
        clockHandler.post(clockTick);
    }

    private void stopClock() {
        if (clockHandler != null) {
            clockHandler.removeCallbacks(clockTick);
            clockHandler = null;
        }
    }

    /**
     * The clock, rescheduled to the next minute boundary rather than polled.
     *
     * A minute display has nothing to do for the other fifty-nine and a half seconds, and this
     * runs on a phone sitting in a car cradle with no charger.
     */
    private final Runnable clockTick = new Runnable() {
        @Override
        public void run() {
            if (clockText != null) {
                Calendar now = Calendar.getInstance();
                clockText.setText(String.format(Locale.US, "%02d:%02d",
                        now.get(Calendar.HOUR_OF_DAY), now.get(Calendar.MINUTE)));
            }
            if (clockHandler != null) {
                long now = System.currentTimeMillis();
                clockHandler.postDelayed(this, 60000L - (now % 60000L) + 250L);
            }
        }
    };

    /**
     * Row height that fits every destination in the panel without scrolling.
     *
     * Nine rows still get the preferred 28dp; a tenth divides the same budget instead of
     * pushing the last row into a scroll, which on a car screen means it may as well not
     * be there.
     */
    private int railRowDp() {
        int count = Math.max(1, screens.length);
        int budget = RAIL_BUDGET_DP - (count - 1) * Ui.S1;
        return Math.max(RAIL_ROW_MIN_DP, Math.min(RAIL_ROW_DP, budget / count));
    }

    private void buildRail() {        railChips.clear();
        railItems.clear();
        railMarkers.clear();
        rail.removeAllViews();

        for (int i = 0; i < screens.length; i++) {
            final int index = i;

            LinearLayout item = Ui.row(this);
            item.setClickable(true);
            item.setFocusable(true);
            item.setOnClickListener(v -> showScreen(index, true));

            // The marker sits OUTSIDE the pill rather than inside it. Inside, a square
            // 3dp bar would poke through the pill's rounded corner.
            View marker = new View(this);
            LinearLayout pill = Ui.row(this);
            pill.setBackground(Ui.rounded(this, 0x00000000, 9f));

            TextView text = Ui.label(this,
                    narrow ? Ui.TYPE_EYEBROW : Ui.TYPE_LABEL, palette.textDim);
            text.setText(narrow ? screens[i].shortTitle() : screens[i].title());
            text.setGravity(narrow ? Gravity.CENTER : Gravity.CENTER_VERTICAL);
            text.setSingleLine(true);

            if (narrow) {
                pill.setPadding(Ui.dp(this, Ui.S5), Ui.dp(this, Ui.S4),
                        Ui.dp(this, Ui.S5), Ui.dp(this, Ui.S4));
                // A minimum width keeps short labels like "RPM" a comfortable target. The
                // text is added plainly rather than with fillWidth(): a weight-1 child of a
                // wrap_content parent measures to zero, so the label would disappear.
                text.setMinWidth(Ui.dp(this, 56));
                pill.addView(text);
                item.addView(pill, new LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT,
                        ViewGroup.LayoutParams.WRAP_CONTENT));
            } else {
                pill.setPadding(Ui.dp(this, Ui.S4), Ui.dp(this, Ui.S4),
                        Ui.dp(this, Ui.S3), Ui.dp(this, Ui.S4));
                pill.addView(text, Ui.fillWidth());

                LinearLayout.LayoutParams mp = new LinearLayout.LayoutParams(
                        Ui.dp(this, 3), ViewGroup.LayoutParams.MATCH_PARENT);
                mp.topMargin = Ui.dp(this, Ui.S3);
                mp.bottomMargin = Ui.dp(this, Ui.S3);
                item.addView(marker, mp);

                LinearLayout.LayoutParams pp = Ui.fillWidth();
                pp.leftMargin = Ui.dp(this, Ui.S1 + 2);
                item.addView(pill, pp);
            }

            // The row needs an EXPLICIT height. The marker inside it is MATCH_PARENT, and
            // a wrap_content parent with a match_parent child measures to the whole
            // available space, so the first row would eat the entire rail and push the
            // other eight past the bottom edge, where they are never laid out at all.
            LinearLayout.LayoutParams ip = narrow
                    ? new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT)
                    : new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT,
                    Ui.dp(this, railRowDp()));
            ip.bottomMargin = Ui.dp(this, narrow ? 0 : Ui.S1);
            ip.leftMargin = Ui.dp(this, narrow ? Ui.S1 : 0);
            ip.rightMargin = Ui.dp(this, narrow ? Ui.S1 : 0);
            rail.addView(item, ip);

            railItems.add(pill);
            railMarkers.add(marker);
            railChips.add(text);
        }
        updateRail();
    }

    private void updateRail() {
        for (int i = 0; i < railChips.size(); i++) {
            boolean on = i == currentIndex;
            railChips.get(i).setTextColor(on ? palette.accent : palette.textDim);
            railChips.get(i).setTypeface(on ? Ui.bold() : null);
            railItems.get(i).setBackground(Ui.ripple(this, Ui.haze(palette.accent),
                    on ? palette.accentWash() : 0x00000000, 9f));
            if (!narrow) {
                railMarkers.get(i).setBackground(on
                        ? Ui.rounded(this, palette.accent, 2f) : null);
            }
        }
    }

    /**
     * Marks the current screen in the drawer.
     *
     * Deliberately the same three cues the rail uses: accent text, bold, and the accent wash.
     * A phone and a car showing the same app should not disagree about where you are.
     */
    private void updateDrawer() {
        if (drawerDestViews == null) {
            return;
        }
        for (int i = 0; i < drawerDestViews.length; i++) {
            TextView row = drawerDestViews[i];
            if (row == null) {
                continue;
            }
            boolean here = i == currentIndex;
            row.setTextColor(here ? palette.accent : palette.text);
            row.setTypeface(here ? Ui.bold() : null);
            // Wrapped in the ripple rather than a plain fill, because this is the one method
            // that runs after every navigation and would otherwise strip the press feedback.
            row.setBackground(Ui.ripple(this, Ui.haze(palette.accent),
                    here ? palette.accentWash() : 0x00000000, 9f));
        }
    }

    private View buildFooter() {
        LinearLayout wrap = Ui.column(this);

        LinearLayout.LayoutParams hp = Ui.lp(ViewGroup.LayoutParams.MATCH_PARENT, 1);
        hp.topMargin = Ui.dp(this, Ui.S3);
        wrap.addView(Ui.hairline(this, palette.hairline), hp);

        LinearLayout bar = Ui.row(this);
        bar.setPadding(0, Ui.dp(this, Ui.S2), 0, 0);

        footerLeft = Ui.label(this, Ui.eyebrow(this), palette.textDim);
        footerRight = Ui.tnum(Ui.caps(this, Ui.eyebrow(this), palette.primary));
        footerRight.setTypeface(Ui.bold());
        footerRight.setLetterSpacing(0.10f);

        bar.addView(footerLeft);
        bar.addView(Ui.gap(this));
        bar.addView(footerRight);
        wrap.addView(bar);
        return wrap;
    }

    // ----------------------------------------------------------------- screens

    private void showScreen(int index, boolean notifyPi) {
        currentIndex = Math.floorMod(index, screens.length);
        screen = screens[currentIndex];

        contentHost.removeAllViews();
        View content = screen.build(this, palette, this);
        contentHost.addView(content, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        if (mastheadTitle != null) {
            mastheadTitle.setText(screen.title());
        }
        if (!reduceMotion()) {
            content.setAlpha(0f);
            content.setTranslationY(Ui.dp(this, 10));
            content.animate().alpha(1f).translationY(0f).setDuration(220).start();
        }

        updateRail();
        updateDrawer();
        prefs.edit().putInt("screen", currentIndex).apply();

        if (notifyPi && screen.piScreen() >= 0 && online) {
            pushPiScreen(screen.piScreen());
        }
        if (screen instanceof RoofScreen) {
            refreshRoof();
        }
        screen.bind(latest);
    }

    private void pushPiScreen(int piScreen) {
        new Thread(() -> {
            try {
                pi.setScreen(piScreen);
            } catch (Exception e) {
                handler.post(() -> toast("Pi did not accept the screen change", true));
            }
        }).start();
    }

    // ----------------------------------------------------------------- theme sync

    /**
     * Mirror the app's scheme and dark/light mode onto the Pi.
     *
     * The Pi caches settings for the ESP32, so this is what makes the round display
     * follow the phone: the Pi forward it as THEME:<scheme>,<0|1> and the ESP keeps
     * it in NVS. Without a phone ever connecting, both default to dark aurora.
     *
     * Fire-and-forget on a worker thread - a theme change must never wait on the
     * link, and a failed push simply means the ESP keeps its previous theme.
     */
    private void pushThemeToPi() {
        final String scheme = schemeId;
        final int darkFlag = dark ? 1 : 0;
        final String customA = hex(Palette.customColorA());
        final String customB = hex(Palette.customColorB());
        final boolean custom = Palette.CUSTOM_ID.equals(scheme);
        // Following the theme is the default; the LED screen can switch it off, in which
        // case the strip keeps whatever hard colors the user picked.
        final boolean followTheme = prefs == null || prefs.getBoolean("led_follow_theme", true);
        final Palette palette = followTheme ? Palette.of(scheme, dark) : null;
        final String ramp = palette == null ? null : ledRampFor(palette);
        final String shift = palette == null ? null : hex(palette.shiftColor());
        new Thread(() -> {
            try {
                if (!pi.isConfigured()) {
                    return;
                }
                if (custom) {
                    // Every setting update re-pushes the display's THEME line, so the
                    // colour pair has to be on the Pi before the scheme switches to it.
                    pi.updateSetting("theme_color_a", customA);
                    pi.updateSetting("theme_color_b", customB);
                    pi.updateSetting("theme_dark", darkFlag);
                    pi.updateSetting("theme_scheme", scheme);
                } else {
                    pi.updateSetting("theme_scheme", scheme);
                    pi.updateSetting("theme_dark", darkFlag);
                }
                if (ramp != null) {
                    pi.updateSetting("led_ramp", ramp);
                    pi.updateSetting("led_theme_dim", darkFlag);
                    // The shift flash follows the scheme too, so it is pushed here rather
                    // than left on whichever color the strip was last given.
                    pi.updateSetting("led_shift_color", shift);
                }
            } catch (Exception ignored) {
                // Offline: the Pi still holds whatever theme was last delivered.
            }
        }, "theme-sync").start();
    }

    private static String hex(int color) {
        return String.format("%06X", color & 0xFFFFFF);
    }

    /**
     * The LED strip's color ramp for a palette, as the firmware's RAMP: payload.
     *
     * The phone owns the colors, so it sends them rather than letting the Pi keep a
     * second copy of every scheme. Stops are (rpm:rrggbb) pairs ordered by rpm; the last
     * one is also the rpm at which the strip is completely full.
     *
     * The colors come from {@link Palette#ramp()}, which derives all six from the scheme's
     * own hues - see there for why none of them is a fixed semantic color.
     */
    private static String ledRampFor(Palette p) {
        int[] colors = p.ramp();
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < colors.length; i++) {
            if (i > 0) {
                sb.append(',');
            }
            sb.append(Palette.RAMP_RPMS[i]).append(':').append(hex(colors[i]));
        }
        return sb.toString();
    }

    // ----------------------------------------------------------------- polling

    /**
     * Which poll loop is the current one.
     *
     * onPause() cannot simply interrupt the thread and forget it: interrupt is cooperative,
     * so the old thread can still be inside a two second Bluetooth write when onResume()
     * starts the next loop. Bumping this makes the stale loop and any frames it had already
     * queued no-ops, which matters because both instances now share one PiClient.
     */
    private volatile int pollGen;

    private void startPolling() {
        if (poller != null) {
            return;
        }
        final int gen = ++pollGen;
        poller = new Thread(() -> {
            int tick = 0;
            while (alive && gen == pollGen) {
                if (pi.isConfigured()) {
                    try {
                        Telemetry t = Telemetry.from(pi.telemetry());
                        online = true;
                        handler.post(() -> {
                            if (!alive || gen != pollGen) {
                                return;
                            }
                            copyInto(t);
                            screen.bind(latest);
                            updateLink();
                        });
                        if (tick % STATUS_EVERY == 0) {
                            JSONObject status = pi.status();
                            handler.post(() -> {
                                if (!alive || gen != pollGen) {
                                    return;
                                }
                                applyStatus(status);
                                online = true;
                                updateLink();
                            });
                        }
                        if (tick % ROOF_EVERY == 0 && screen instanceof RoofScreen) {
                            JSONObject roof = pi.roofStatus();
                            handler.post(() -> {
                                if (!alive || gen != pollGen) {
                                    return;
                                }
                                ((RoofScreen) screen).applyRoof(roof);
                            });
                        }
                    } catch (Exception e) {
                        // Refresh even when the link has never been up. This used to be gated
                        // on a previous success, so a link that had never worked showed
                        // OFFLINE with an empty transport list and no reason anywhere on the
                        // screen, which reads as the app doing nothing at all.
                        String reason = e.getMessage() == null ? "" : e.getMessage();
                        if (online || !reason.equals(lastLinkReason)) {
                            online = false;
                            lastLinkReason = reason;
                            handler.post(() -> {
                                if (alive && gen == pollGen) {
                                    updateLink();
                                }
                            });
                        }
                    }
                }
                tick++;
                try {
                    Thread.sleep(POLL_MS);
                } catch (InterruptedException e) {
                    return;
                }
            }
        }, "pi-poll");
        poller.start();
    }

    /** Supersede the running poll loop and drop the reference to it. */
    private void stopPolling() {
        pollGen++;
        if (poller != null) {
            poller.interrupt();
            poller = null;
        }
    }

    /** Telemetry is a fresh object per poll, so copy it into the long-lived one. */
    private void copyInto(Telemetry t) {
        latest.copyFrom(t);
    }

    private void applyStatus(JSONObject status) {
        JSONObject settings = status.optJSONObject("settings");
        if (settings != null) {
            useMph = settings.optBoolean("use_mph", useMph);
            prefs.edit().putBoolean("use_mph", useMph).apply();
            boolean follow = settings.optInt("overview_follow_scheme",
                    overviewFollowScheme ? 1 : 0) == 1;
            if (follow != overviewFollowScheme) {
                overviewFollowScheme = follow;
                prefs.edit().putBoolean("overview_follow_scheme", follow).apply();
                // The Overview bakes its palette into its tiles at build time; rebuild it
                // in place when the mode changes under the driver (e.g. from the web UI).
                if (screen instanceof OverviewScreen) {
                    showScreen(currentIndex, false);
                }
            }
        }
        screen.applyStatus(status);
    }

    private void refreshRoof() {
        new Thread(() -> {
            try {
                JSONObject roof = pi.roofStatus();
                handler.post(() -> {
                    if (screen instanceof RoofScreen) {
                        ((RoofScreen) screen).applyRoof(roof);
                    }
                });
            } catch (Exception e) {
                handler.post(() -> {
                    if (screen instanceof RoofScreen) {
                        ((RoofScreen) screen).applyRoof(null);
                    }
                });
            }
        }).start();
    }

    /** The last failure reason already rendered, so the poll loop does not redraw it. */
    private String lastLinkReason = "";

    private void updateLink() {
        String text;
        int color;
        if (!pi.isConfigured()) {
            text = "SET UP";
            color = palette.warn;
        } else if (online) {
            text = "LINKED";
            color = palette.good;
        } else {
            text = "OFFLINE";
            color = palette.bad;
        }
        if (linkPill != null) {
            linkPill.setText(text);
            linkPill.setTextColor(color);
            GradientDrawable pill = Ui.rounded(this, palette.washOf(color), 99f);
            pill.setStroke(Math.max(1, Ui.dp(this, 1)), Palette.alpha(color, 0.45f));
            linkPill.setBackground(pill);
        }
        if (footerLeft != null) {
            footerLeft.setText(pi.isConfigured() ? linkSummary() : "No Pi set up, see System");
        }
        if (footerRight != null) {
            String state = !online ? "OFFLINE"
                    : latest.sleeping ? "PI ASLEEP"
                    : latest.demoMode ? "DEMO" : "LIVE";
            footerRight.setText(String.format(Locale.US, "%s  \u00b7  %d rpm", state, latest.rpm));
        }
        // The System screen lists the whole chain, and the link state is exactly when that
        // list changes, so it is refreshed from here rather than left to go stale.
        if (screen instanceof SystemScreen) {
            ((SystemScreen) screen).refreshTransport();
        }
        rememberTransport();
    }

    /**
     * Persist which transport is carrying the link, so the next launch starts there.
     *
     * A cold start otherwise tries the tether first, and on a phone with no cable that is
     * a 1.5s connect timeout before Bluetooth is even considered - the "it takes a moment
     * to connect every time I open it" complaint. With Bluetooth's answer remembered, the
     * first poll of the next launch goes straight to the link that was working.
     */
    private void rememberTransport() {
        if (!online || prefs == null) {
            return;
        }
        String via = pi.activeTransport();
        if (!via.isEmpty() && !via.equals(prefs.getString(KEY_LAST_TRANSPORT, ""))) {
            prefs.edit().putString(KEY_LAST_TRANSPORT, via).apply();
        }
    }

    // -------------------------------------------------------------------- host

    @Override
    public PiClient pi() {
        return pi;
    }

    @Override
    public void toast(String message, boolean error) {
        Toast.makeText(this, message, error ? Toast.LENGTH_LONG : Toast.LENGTH_SHORT).show();
    }

    @Override
    public void refreshNow() {
        new Thread(() -> {
            try {
                JSONObject status = pi.status();
                handler.post(() -> {
                    online = true;
                    applyStatus(status);
                    updateLink();
                });
            } catch (Exception e) {
                // the poll loop owns marking the link offline
            }
        }).start();
        refreshRoof();
    }

    @Override
    public boolean useMph() {
        return useMph;
    }

    @Override
    public String piAddress() {
        return prefs.getString("address", PiClient.DEFAULT_ADDRESS);
    }

    @Override
    public String piToken() {
        return prefs.getString("token", "");
    }

    @Override
    public void applyConnection(String address, String token) {
        prefs.edit().putString("address", address).putString("token", token).apply();
        // Rebuilding the Bluetooth transports closes the old ones; close() waits for an
        // in-flight socket exchange up to its connect timeout. Doing that on the UI thread
        // could freeze the app for several seconds when Connect is tapped mid-poll, so the
        // reconfigure runs on its own worker.
        btControl.execute(() -> {
            String currentAddress = prefs.getString("address", PiClient.DEFAULT_ADDRESS);
            String currentToken = prefs.getString("token", "");
            pi.configure(currentAddress, currentToken);
            // The Bluetooth transports carry the token they were built with, so a new one
            // has to reach them explicitly.
            pi.setBluetooth(this, btDevices, currentToken);
            refreshNow();
        });
    }

    @Override
    public void stepPiScreen(boolean forward) {
        new Thread(() -> {
            try {
                pi.stepScreen(forward);
            } catch (Exception e) {
                handler.post(() -> toast("Pi did not respond", true));
            }
            refreshNow();
        }).start();
    }

    @Override
    public void openScreen(Class<? extends Screen> type) {
        for (int i = 0; i < screens.length; i++) {
            if (type.isInstance(screens[i])) {
                showScreen(i, true);
                return;
            }
        }
    }

    @Override
    public void reapplyTheme() {
        pushThemeToPi();
    }

    @Override
    public String currentScheme() {
        return schemeId;
    }

    @Override
    public void setScheme(String schemeId) {
        if (schemeId == null || schemeId.equals(this.schemeId)) {
            return;
        }
        this.schemeId = schemeId;
        prefs.edit().putString("scheme", schemeId).apply();
        rebuildUi();
        pushThemeToPi();
    }

    @Override
    public int customSchemeColorA() {
        return Palette.customColorA();
    }

    @Override
    public int customSchemeColorB() {
        return Palette.customColorB();
    }

    @Override
    public void setCustomSchemeColors(int a, int b) {
        Palette.setCustomColors(a, b);
        schemeId = Palette.CUSTOM_ID;
        prefs.edit()
                .putString("scheme", schemeId)
                .putInt("scheme_color_a", Palette.customColorA())
                .putInt("scheme_color_b", Palette.customColorB())
                .apply();
        rebuildUi();
        pushThemeToPi();
    }

    @Override
    public boolean overviewFollowScheme() {
        return overviewFollowScheme;
    }

    /**
     * The stored left margin, in dp, for this window.
     *
     * Zero on a phone: the bar is the head unit's, and a phone has neither that chrome nor
     * the width to give away - even though the two instances share one preference file.
     * Clamped rather than trusted, because a value past the maximum would push the page
     * names off the opposite edge with no way back except clearing app data.
     */
    private int edgeInset() {
        if (narrow) {
            return 0;
        }
        return Math.max(0, Math.min(EDGE_LEFT_MAX_DP,
                prefs.getInt(KEY_EDGE_LEFT_DP, EDGE_LEFT_CAR_DP)));
    }

    /**
     * Move the shell clear of the head unit's left bar, live.
     *
     * Applied as padding on `root` rather than by rebuilding: the chip that drives this is
     * tapped while watching the page names come out from under the bar, and a rebuild would
     * throw away every other piece of state on the page mid-look.
     */
    private void setEdgeInset(int dp) {
        int clamped = Math.max(0, Math.min(EDGE_LEFT_MAX_DP, dp));
        prefs.edit().putInt(KEY_EDGE_LEFT_DP, clamped).apply();
        if (root != null) {
            root.setPadding(Ui.dp(this, Ui.S4 + clamped), Ui.dp(this, Ui.S3),
                    Ui.dp(this, Ui.S4), Ui.dp(this, Ui.S3));
        }
        if (edgeButton != null) {
            edgeButton.setText(edgeLabel());
        }
    }

    private String edgeLabel() {
        return "Edge " + edgeInset();
    }

    /** Step the left margin to the next preset, wrapping back to zero after the last. */
    private void cycleEdge() {
        int now = edgeInset();
        int next = EDGE_PRESETS[0];
        for (int preset : EDGE_PRESETS) {
            if (preset > now) {
                next = preset;
                break;
            }
        }
        setEdgeInset(next);
    }

    // ---------------------------------------------------------------- lifecycle

    /**
     * Back closes the drawer before it leaves the app.
     *
     * A dropdown that swallows back would exit the app with it still on screen, which reads
     * as a crash rather than a dismissal.
     */
    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (drawerHost != null && drawerHost.getVisibility() == View.VISIBLE) {
            closeDrawer();
            return;
        }
        super.onBackPressed();
    }

    /**
     * Ask for Nearby devices on Android 12 and later.
     *
     * Asked once, not nagged: the transports already report "needs the Nearby devices
     * permission" as their reason, and refusing is a legitimate choice for someone who
     * only ever uses the cable. The System screen shows the state either way.
     */
    private void requestBluetoothPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) {
            return;         // install-time permission before Android 12
        }
        if (checkSelfPermission(Manifest.permission.BLUETOOTH_CONNECT)
                == PackageManager.PERMISSION_GRANTED) {
            return;
        }
        requestPermissions(new String[]{Manifest.permission.BLUETOOTH_CONNECT}, REQ_BLUETOOTH);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions,
                                          int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQ_BLUETOOTH) {
            return;
        }
        // Rebuild the chain either way: the transports cache their readiness, so a grant
        // would otherwise not take effect until the next launch. Off the UI thread for the
        // same reason applyConnection is: closing an old transport can wait out an
        // in-flight connect.
        btControl.execute(() -> {
            pi.setBluetooth(this, btDevices, prefs.getString("token", ""));
            pi.preferTransport(prefs.getString(KEY_LAST_TRANSPORT, ""));
            handler.post(this::updateLink);
        });
    }

    /**
     * What the footer says the link is, so which transport is carrying it is never a
     * mystery. The address is meaningless once the tether is out, so say the profile then.
     */
    private String linkSummary() {
        String via = pi.activeTransport();
        if (via.isEmpty()) {
            return pi.baseUrl().isEmpty() ? "Bluetooth" : pi.baseUrl();
        }
        if ("USB tether".equals(via)) {
            return pi.baseUrl();
        }
        return via;
    }

    @Override
    protected void onResume() {
        super.onResume();
        Log.i(TAG, "resume " + describeThis());
        // Coming back into view clears the failure backoff and any transport cooldown. The
        // Pi may well have been power-cycled while the app was hidden, and making the first
        // poll of a resume wait out a timer that built up in the background is exactly the
        // "stuck, close it and reopen" behavior this link used to have.
        if (pi != null) {
            pi.clearBackoff();
        }
        startPolling();
        refreshNow();
    }

    @Override
    protected void onPause() {
        super.onPause();
        Log.i(TAG, "pause " + describeThis());
        // Stop the poll loop while hidden: a backgrounded app holding a 4Hz poll
        // open on the tether just drains the phone.
        stopPolling();
    }

    @Override
    protected void onDestroy() {
        Log.i(TAG, "destroy " + describeThis() + " finishing=" + isFinishing());
        alive = false;
        stopPolling();
        stopClock();
        if (batteryReceiver != null) {
            unregisterReceiver(batteryReceiver);
            batteryReceiver = null;
        }
        // Release any Bluetooth socket rather than leaving it to the process teardown: an
        // RFCOMM connection left open keeps the Pi's listener occupied. Refcounted, because
        // the car screen and the phone can both have an instance and only the last one may
        // take the link down.
        if (pi != null) {
            PiLink.release(pi);
        }
        btControl.shutdownNow();
        super.onDestroy();
    }

    /**
     * Which instance and which display this is, for the lifecycle log.
     *
     * The Android Auto loop was invisible in logcat because the app logged no lifecycle at
     * all, so "the app closed" had no trace anywhere. These lines make the next one
     * readable from a laptop: two different hashes or task ids on one launch means the
     * car screen and the phone are running separate instances, which is now expected, and
     * a rapid alternation of them would mean something is still recreating the activity.
     */
    private String describeThis() {
        // getWindowManager().getDefaultDisplay() rather than Activity#getDisplay(): the
        // latter is API 30 and this app still supports 26.
        android.view.Display d = getWindowManager().getDefaultDisplay();
        int display = d == null ? -1 : d.getDisplayId();
        return Integer.toHexString(System.identityHashCode(this))
                + " display=" + display
                + " task=" + getTaskId();
    }

    @Override
    public void onConfigurationChanged(android.content.res.Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        DisplayMetrics dm = getResources().getDisplayMetrics();
        boolean nowNarrow = Math.round(dm.widthPixels / dm.density) < 600;
        if (nowNarrow != narrow) {
            narrow = nowNarrow;
            rebuildUi();
        }
    }
}
