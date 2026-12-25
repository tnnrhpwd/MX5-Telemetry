package com.mx5.remote;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import androidx.annotation.NonNull;
import androidx.car.app.CarContext;
import androidx.car.app.Screen;
import androidx.car.app.model.Action;
import androidx.car.app.model.CarIcon;
import androidx.car.app.model.GridItem;
import androidx.car.app.model.GridTemplate;
import androidx.car.app.model.Header;
import androidx.car.app.model.ItemList;
import androidx.car.app.model.Template;
import androidx.core.graphics.drawable.IconCompat;
import androidx.lifecycle.Lifecycle;
import androidx.lifecycle.LifecycleEventObserver;

/**
 * The in-motion view.
 *
 * This exists because a parked "game" app is hidden by Android Auto as soon as the car
 * moves. A templated session is allowed to stay up, but only through host-rendered
 * templates: the app supplies text, the host decides the layout, the font sizes and how
 * much may be shown at once. That is deliberate - it is what keeps the screen glanceable
 * instead of turning the head unit into a second instrument cluster.
 *
 * The content mirrors the Android app's Overview page, minus the things that need
 * looking at rather than glancing at (the shift ladder, the fuel bar). Values come first
 * and labels second because the host draws the row title large: at a red light the eye
 * should land on "42 mph", not on the word "Speed".
 *
 * Six rows, in the order a driver would want them, and no more. A `Pane` scrolls when it
 * does not fit, and on this head unit it does not: the projected display is 919x480 at
 * 209dpi, which is 367dp tall, and a pane row plus the template header leaves room for
 * about six. Battery volts and average MPG fitted at 800x480 in the mock and would sit
 * below the fold in the car, where reaching them needs a scroll - which is exactly what a
 * driving surface must not ask for. They stay on the parked dashboard.
 */
public class Mx5CarScreen extends Screen {

    private static final String PREFS = "mx5";
    private static final long POLL_MS = 1000;

    private final PiClient pi;
    private final SharedPreferences prefs;
    private final Handler handler = new Handler(Looper.getMainLooper());

    /** Last successful reading, or null before the first one arrives. */
    private volatile Telemetry latest;

    /**
     * When {@link #latest} was last confirmed live, on {@link SystemClock#elapsedRealtime()}.
     *
     * A frozen number on a moving car is worse than no number. A dropped tether used to
     * leave the last reading on screen for as long as the session ran, which looks
     * exactly like a live one - the same failure the Pi's `can_connected` and the panel's
     * link-lost screen exist to prevent. Zero until the first fresh reading.
     *
     * Monotonic, not wall clock: a phone that syncs its time after boot can jump the
     * clock any direction, and a backwards jump would make an hour-old reading look
     * seconds old.
     */
    private volatile long lastFreshMs;

    /** A reading older than this is treated as absent. */
    private static final long STALE_MS = 3000;

    /** True while a fetch is in flight, so a slow link cannot pile up requests.
     *  Volatile: written by the worker thread and read by the main-thread poll, and a
     *  stale `true` here would stop polling for the rest of the session. */
    private volatile boolean fetching;

    /** Set when the host is done with this screen. See fetchOnce(): a reply that lands
     *  after teardown must not ask a destroyed screen to redraw. */
    private volatile boolean destroyed;

    private final Runnable poll = new Runnable() {
        @Override
        public void run() {
            fetchOnce();
            handler.postDelayed(this, POLL_MS);
        }
    };

    public Mx5CarScreen(@NonNull CarContext context) {
        super(context);

        SharedPreferences prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        this.prefs = prefs;
        pi = PiLink.acquire();
        // Only configure the shared client when nobody has yet. configure() rebuilds the
        // transport chain, and the parked dashboard may be mid-request on the same client.
        if (!pi.isConfigured()) {
            pi.configure(prefs.getString("address", PiClient.DEFAULT_ADDRESS),
                    prefs.getString("token", ""));
        }

        // Build the Bluetooth half of the chain here too.
        //
        // This is the in-motion app, and it is a separate package with its own process:
        // the phone activity in *this* package is the only other thing that ever set the
        // link up. So car sessions started from the head unit alone - which is the normal
        // way to use this one - had a chain of exactly one transport, HTTP over the USB
        // tether, and showed "--" for everything the moment the cable was out. That is the
        // one situation this app exists for.
        //
        // Constructing the transports needs no permission: they report "Needs the Nearby
        // devices permission" until it is granted, and a car Screen cannot ask for it. The
        // phone activity in this package does ask, so opening MX5 Drive once on the phone
        // is what enables Bluetooth here.
        //
        // The same visit is what sets the token: this is a separate package, so `mx5`
        // SharedPreferences start empty even if the parked app has been configured. Over
        // the USB tether that does not matter (HTTP is unauthenticated); over Bluetooth the
        // Pi requires the token only when it has one configured, so a fresh install will
        // connect on the cable and be rejected on Bluetooth until it is entered here.
        if (!pi.bluetoothConfigured()) {
            pi.setBluetooth(context, BtDevices.source(context, prefs),
                    prefs.getString("token", ""));
            pi.preferTransport(prefs.getString(MainActivity.KEY_LAST_TRANSPORT, ""));
        }

        // Screen has no onDestroy() of its own in 1.4.0; its lifecycle is the hook.
        // Polling only runs while the screen is visible, and the shared client is
        // released when the host is finished with this screen.
        getLifecycle().addObserver((LifecycleEventObserver) (source, event) -> {
            if (event == Lifecycle.Event.ON_START) {
                // A car session can start long after the last attempt failed, so the
                // reason for backing off no longer holds. Keeps the sticky transport.
                pi.clearBackoff();
                handler.removeCallbacks(poll);
                handler.post(poll);
            } else if (event == Lifecycle.Event.ON_STOP) {
                handler.removeCallbacks(poll);
            } else if (event == Lifecycle.Event.ON_DESTROY) {
                destroyed = true;
                handler.removeCallbacksAndMessages(null);
                PiLink.release(pi);
            }
        });
    }

    private void fetchOnce() {
        if (fetching || !pi.isConfigured()) {
            return;
        }
        fetching = true;
        new Thread(() -> {
            Telemetry fetched = null;
            try {
                fetched = Telemetry.from(pi.telemetry());
            } catch (Exception ignored) {
                // Offline: keep the previous reading rather than blanking the screen.
            } finally {
                fetching = false;
            }
            if (fetched != null && !destroyed) {
                latest = fetched;
                if (fetched.canConnected) {
                    lastFreshMs = SystemClock.elapsedRealtime();
                }
                handler.post(Mx5CarScreen.this::invalidate);
            }
        }, "car-poll").start();
    }

    @NonNull
    @Override
    public Template onGetTemplate() {
        final Telemetry newest = latest;
        // Only show a reading while it is both recent and reported live by the Pi. Six
        // tiles of "--" say "no data" honestly; a stale 42 mph says "you are doing 42".
        final boolean stale = newest == null
                || !newest.canConnected
                || SystemClock.elapsedRealtime() - lastFreshMs > STALE_MS;
        final Telemetry t = stale ? null : newest;

        // Before the first reading there is nothing to show. The host's progress indicator
        // is only right then: a lost link later shows "--" in the tiles below, because
        // six tiles of dashes is a statement and a spinner for ever is not. A loading grid
        // must carry no list - GridTemplate.Builder.build() throws otherwise, the same
        // way the old loading Pane did.
        if (newest == null) {
            return new GridTemplate.Builder()
                    .setHeader(header("MX5"))
                    .setLoading(true)
                    .build();
        }

        // Re-read every time rather than caching at session start: the units toggle
        // lives on the phone, and a stale copy here would show mph until the car
        // session is restarted. SharedPreferences reads are served from memory.
        boolean mph = prefs.getBoolean("use_mph", true);
        String unit = mph ? "mph" : "km/h";

        // A grid of tiles rather than a list of rows: value large on the tile, label under
        // it and an icon to find it at a glance. Tapping the speed tile switches the
        // units, which is the one thing on this screen worth touching while parked.
        final boolean mphNow = mph;
        GridItem speedTile = tile(R.drawable.ic_tile_speed,
                value(t == null ? null : t.speedForDisplay(mphNow) + " " + unit), "Speed");
        if (t != null) {
            speedTile = new GridItem.Builder()
                    .setTitle(t.speedForDisplay(mphNow) + " " + unit)
                    .setText("Speed")
                    .setImage(icon(R.drawable.ic_tile_speed), GridItem.IMAGE_TYPE_ICON)
                    .setOnClickListener(() -> {
                        prefs.edit().putBoolean("use_mph", !mphNow).apply();
                        invalidate();
                    })
                    .build();
        }
        ItemList tiles = new ItemList.Builder()
                .addItem(speedTile)
                .addItem(tile(R.drawable.ic_tile_rpm,
                        value(t == null ? null : String.valueOf(t.rpm)), "RPM"))
                .addItem(tile(R.drawable.ic_tile_gear,
                        value(t == null ? null : t.gearText()), "Gear"))
                .addItem(tile(R.drawable.ic_tile_coolant,
                        value(t == null ? null : t.coolantTempF + " \u00b0F"), "Coolant"))
                .addItem(tile(R.drawable.ic_tile_fuel,
                        value(t == null ? null : Math.round(t.fuelLevelPercent) + "%"), "Fuel"))
                .addItem(tile(R.drawable.ic_tile_range,
                        value(t == null ? null : t.rangeMiles + " mi"), "Range"))
                .build();

        // The header carries the link state: a dash-filled grid with no explanation reads
        // as a broken app, while "offline" says the Pi link is the one missing.
        return new GridTemplate.Builder()
                .setHeader(header(t == null ? "MX5 \u00b7 offline" : "MX5"))
                .setSingleList(tiles)
                .setItemSize(GridTemplate.ITEM_SIZE_MEDIUM)
                .build();
    }

    private static String value(String v) {
        return v == null ? "--" : v;
    }

    private Header header(String title) {
        return new Header.Builder()
                .setTitle(title)
                .setStartHeaderAction(Action.APP_ICON)
                .build();
    }

    private CarIcon icon(int res) {
        return new CarIcon.Builder(
                IconCompat.createWithResource(getCarContext(), res)).build();
    }

    /** One dashboard tile: an icon, the reading large, and what it is. */
    private GridItem tile(int iconRes, String value, String label) {
        return new GridItem.Builder()
                .setTitle(value)
                .setText(label)
                .setImage(icon(iconRes), GridItem.IMAGE_TYPE_ICON)
                .build();
    }
}
