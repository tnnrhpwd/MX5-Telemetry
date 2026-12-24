package com.mx5.remote;

import android.content.Context;
import android.util.Log;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Talks to the Pi, over whichever transport currently works.
 *
 * The tether is tried first because it is fastest and charges the phone. If it is not
 * there, the Bluetooth transports take over, SPP before BLE. Whichever worked is
 * remembered, so the common case is a single attempt; only after that transport fails is
 * the rest of the chain re-tried.
 *
 * Every public method here is unchanged from when this was HTTP only, so no screen had to
 * be touched when Bluetooth was added. All of the transport choice is in request().
 */
public final class PiClient {

    /**
     * The Pi's address on its own USB tether — what the link uses when the phone has not
     * been told otherwise.
     *
     * Here rather than in each caller because it was duplicated in MainActivity and again
     * in Mx5CarScreen, which is how two screens end up pointing at different Pis after
     * one of them is edited.
     */
    public static final String DEFAULT_ADDRESS = "192.168.42.100:5000";

    /** How long to stop trying after every transport has failed, before escalation. */
    private static final long FAIL_BACKOFF_MIN_MS = 2000;

    /**
     * Ceiling for the "everything failed" backoff.
     *
     * This used to be a flat 4s. A link that had genuinely gone away was then re-walked
     * every 4s for ever, and every walk paid the tether's connect timeout plus a
     * connectGatt(), which is exactly the hammering that leaves Android's Bluetooth stack
     * refusing new connections until the app is restarted. It grows now and resets the
     * moment anything works.
     *
     * Ten seconds, not twenty: this is also the worst-case delay between the Pi finishing
     * its boot and the app noticing it, which is the most common "it takes ages to link
     * up" case there is. A hand-driven retry is one press away on the System screen.
     */
    private static final long FAIL_BACKOFF_MAX_MS = 10000;

    /**
     * How long a single transport sits out after it fails.
     *
     * Two things went wrong without this. A phone with no USB tether paid the 1.5s connect
     * timeout on the tether on every single chain walk, because the tether address is
     * always configured. And one dropped Bluetooth exchange cleared the sticky transport,
     * so the next request had to lose that same 1.5s before retrying the link that had
     * merely hiccuped. Both made a working link feel broken. The skip grows while a
     * transport keeps failing and is dropped the moment it answers.
     */
    private static final long COOLDOWN_MIN_MS = 10000;
    private static final long COOLDOWN_MAX_MS = 60000;

    /**
     * How long a link may go unproven before its connections are dropped on principle.
     *
     * While the app is hidden there is no polling, so the last success can be minutes
     * old. By then the Pi may have rebooted, the phone may have left and come back, and
     * the socket may be a half-open husk that looks perfectly healthy: writing to it
     * succeeds and the reply never comes. Paying one reconnect is much cheaper than
     * paying the reply timeout on the first request and again while the chain is walked.
     */
    private static final long STALE_LINK_MS = 60000;

    /**
     * Why each transport failed is logged, not just stored.
     *
     * There was no logging in this app at all, so a link that failed left nothing behind
     * anywhere: no message on the screen, and nothing in logcat to read from a laptop.
     * That is the whole reason a failure here took an HCI capture to diagnose.
     */
    private static final String TAG = "MX5Link";

    private final HttpTransport http = new HttpTransport();
    /**
     * An immutable snapshot of the transports, replaced whole by rebuildChain().
     *
     * The poll thread iterates the chain while the UI thread can reconfigure or rebuild
     * the Bluetooth transports (Connect / permission grant / token edit). A mutable
     * ArrayList shared across those threads could throw ConcurrentModificationException
     * or walk a half-rebuilt chain; a volatile snapshot cannot.
     */
    private volatile List<LinkTransport> chain = Collections.emptyList();
    private volatile SppTransport spp;
    private volatile BleTransport ble;
    private volatile String token = "";

    /** The transport that last worked. Tried first, so the normal case costs one attempt. */
    private volatile LinkTransport active;

    /** Set when everything failed, so a poll loop does not hammer dead links. */
    private volatile long retryAfter;
    private volatile String lastError = "";

    /**
     * Per-transport failure memory, keyed by identity.
     *
     * Identity, not equals: these are the three singletons in the chain and nothing else
     * is ever used as a key.
     */
    private final java.util.IdentityHashMap<LinkTransport, Health> health =
            new java.util.IdentityHashMap<>();

    private static final class Health {
        long skipUntil;
        int failures;
    }

    /** Consecutive "nothing reached the Pi" results, used to escalate the backoff. */
    private volatile int failStreak;

    /**
     * When each transport last answered, so the next attempt can start where the link
     * actually is rather than where the fixed chain says it should be.
     *
     * This is the difference between a hiccup and a demotion. Clearing the sticky
     * transport after one dropped exchange used to send the next request to the head of
     * the chain, which is the tether - and on a phone with no cable that is a wasted 1.5s
     * connect on every recovery, twice over, while the Bluetooth link that had merely
     * stuttered sat at the back of the queue.
     */
    private final java.util.IdentityHashMap<LinkTransport, Long> lastGood =
            new java.util.IdentityHashMap<>();

    /** When anything last answered, or 0 before the first success. */
    private volatile long lastSuccessAt;

    private boolean allowed(LinkTransport t) {
        synchronized (health) {
            Health h = health.get(t);
            return h == null || System.currentTimeMillis() >= h.skipUntil;
        }
    }

    private long lastGoodAt(LinkTransport t) {
        synchronized (health) {
            Long when = lastGood.get(t);
            return when == null ? 0L : when;
        }
    }

    private void markGood(LinkTransport t) {
        long now = System.currentTimeMillis();
        synchronized (health) {
            health.remove(t);
            lastGood.put(t, now);
        }
        lastSuccessAt = now;
        failStreak = 0;
    }

    private void markBad(LinkTransport t) {
        synchronized (health) {
            Health h = health.get(t);
            if (h == null) {
                h = new Health();
                health.put(t, h);
            }
            h.failures++;
            long delay = COOLDOWN_MIN_MS << Math.min(h.failures - 1, 3);
            if (delay > COOLDOWN_MAX_MS) {
                delay = COOLDOWN_MAX_MS;
            }
            h.skipUntil = System.currentTimeMillis() + delay;
        }
    }

    public void configure(String baseUrl, String token) {
        http.configure(baseUrl, token);
        this.token = token == null ? "" : token.trim();
        // A fresh configuration is a fresh start: stale total-failure backoff from the
        // previous address/token must not delay the first request.
        retryAfter = 0;
        failStreak = 0;
        lastError = "";
        rebuildChain();
    }

    /**
     * Enable the Bluetooth half of the chain.
     *
     * Separate from configure() because it needs a Context and a device source, neither of
     * which the HTTP path has any use for.
     *
     * Any transports already here are closed, not just replaced. They hold a live RFCOMM
     * socket or GATT client, and dropping the reference without closing it left a second
     * client on the same peripheral: the Pi kept the old session and Android refused the
     * next write with status 201. This is called again whenever the token changes or the
     * permission is granted, so it has to be safe to call twice.
     */
    public void setBluetooth(Context context, BtTransport.DeviceSource devices, String token) {
        closeBluetooth();
        this.token = token == null ? "" : token.trim();
        this.spp = new SppTransport(this.token, devices);
        this.ble = new BleTransport(context, this.token, devices);
        rebuildChain();
        active = null;
        retryAfter = 0;
        failStreak = 0;
        lastError = "";
        lastSuccessAt = 0;
        synchronized (health) {
            health.clear();
            lastGood.clear();
        }
    }

    private void closeBluetooth() {
        for (LinkTransport t : new LinkTransport[]{spp, ble}) {
            if (t == null) {
                continue;
            }
            try {
                t.close();
            } catch (Exception ignored) {
                // Replacing a transport is not a reason to fail.
            }
        }
        spp = null;
        ble = null;
    }

    /**
     * Whether the Bluetooth half of the chain exists yet.
     *
     * A second activity instance shares this client, and must not rebuild the transports:
     * that would drop the one already carrying the link and abandon its connection.
     */
    public boolean bluetoothConfigured() {
        return ble != null;
    }

    private void rebuildChain() {
        List<LinkTransport> next = new ArrayList<>();
        next.add(http);
        SppTransport s = spp;
        BleTransport b = ble;
        if (s != null) {
            next.add(s);
        }
        if (b != null) {
            next.add(b);
        }
        chain = Collections.unmodifiableList(next);
    }

    public String baseUrl() {
        return http.baseUrl();
    }

    /** True if there is anything to try: an address, or a paired Pi for Bluetooth. */
    public boolean isConfigured() {
        for (LinkTransport t : chain) {
            if (t.isReady()) {
                return true;
            }
        }
        return false;
    }

    /** Label of the transport currently in use, or "" before anything has worked. */
    public String activeTransport() {
        LinkTransport t = active;
        return t == null ? "" : t.label();
    }

    /** One line per transport: what it is and whether it can be used. */
    public List<String> transportReport() {
        List<String> out = new ArrayList<>();
        for (LinkTransport t : chain) {
            boolean isActive = t == active;
            String state = t.isReady() ? (isActive ? "in use" : "available") : t.unavailableReason();
            // A colon, not an em dash: the house style forbids an em dash in anything a
            // person reads, and this is rendered on the System screen.
            out.add(t.label() + ": " + state);
        }
        if (out.isEmpty()) {
            out.add("No transports configured");
        }
        // Why the last attempt failed. A transport can report itself ready and still fail
        // to open on every try, and without this line the screen showed OFFLINE with no
        // reason anywhere: the exception was caught, stored, and never read.
        if (!lastError.isEmpty()) {
            out.add("Last error: " + lastError);
        }
        return Collections.unmodifiableList(out);
    }

    /** Why the last attempt failed, or "" if the last one worked. */
    public String lastError() {
        return lastError;
    }

    /** Forget which transport worked, so the chain is walked from the top again. */
    public void resetTransports() {
        active = null;
        retryAfter = 0;
        lastError = "";
        failStreak = 0;
        synchronized (health) {
            health.clear();
            lastGood.clear();
        }
    }

    /**
     * Start on the transport that carried the link last time the app ran.
     *
     * Ignored when that transport cannot be used now, and it never overrides a working
     * choice, because it is only called straight after the chain is rebuilt.
     */
    public void preferTransport(String label) {
        if (label == null || label.isEmpty()) {
            return;
        }
        for (LinkTransport t : chain) {
            if (label.equals(t.label()) && t.isReady()) {
                active = t;
                Log.i(TAG, "starting on " + label + ", which is what worked last time");
                return;
            }
        }
    }

    /**
     * Drop every connection and forget the failure history, for a deliberate retry.
     *
     * This is what the System screen's Reconnect button calls. Closing the transports is
     * the part that matters: it releases the RFCOMM socket and the GATT client, so the Pi
     * frees the old session and the next request does a fresh hello instead of talking
     * into a socket whose other end has gone. Without it the only way to get that was to
     * force-stop the app.
     */
    public synchronized void reconnect() {
        for (LinkTransport t : chain) {
            try {
                t.close();
            } catch (Exception ignored) {
                // Closing a transport during teardown is never worth failing over.
            }
        }
        active = null;
        retryAfter = 0;
        lastError = "";
        failStreak = 0;
        lastSuccessAt = 0;
        synchronized (health) {
            health.clear();
            lastGood.clear();
        }
    }

    /**
     * Forget the recovery timers because the user is looking at the screen again.
     *
     * Coming back into view is a fresh start: the Pi may have been power-cycled while the
     * app was hidden, and making the first poll after a resume wait out a backoff that
     * built up in the background is the sort of thing that reads as "the app is stuck and
     * needs reopening". Keeps the sticky transport, so an already-good Bluetooth link is
     * still used first.
     */
    public void clearBackoff() {
        retryAfter = 0;
        failStreak = 0;
        synchronized (health) {
            health.clear();
        }
    }

    public void close() {
        for (LinkTransport t : chain) {
            try {
                t.close();
            } catch (Exception ignored) {
                // Nothing useful to do while shutting down.
            }
        }
        active = null;
    }

    public JSONObject status() throws IOException, JSONException {
        return new JSONObject(request("GET", "/api/status", null));
    }

    public JSONObject telemetry() throws IOException, JSONException {
        return new JSONObject(request("GET", "/api/telemetry", null));
    }

    public JSONObject roofStatus() throws IOException, JSONException {
        return new JSONObject(request("GET", "/api/roof/status", null));
    }

    public JSONObject setScreen(int screen) throws IOException, JSONException {
        return new JSONObject(request("POST", "/api/screen/" + screen, "{}"));
    }

    public JSONObject stepScreen(boolean forward) throws IOException, JSONException {
        return new JSONObject(request("POST", forward ? "/api/screen/next" : "/api/screen/prev", "{}"));
    }

    public JSONObject updateSetting(String name, Object value) throws IOException, JSONException {
        JSONObject body = new JSONObject();
        body.put("name", name);
        body.put("value", value);
        return new JSONObject(request("POST", "/api/settings/update", body.toString()));
    }

    /** Forward a bench command to the LED strip: SELFTEST, IDENTIFY, DEMO:&lt;rpm&gt;, DEMO:OFF. */
    public JSONObject ledCommand(String command) throws IOException, JSONException {
        JSONObject body = new JSONObject();
        body.put("command", command);
        return new JSONObject(request("POST", "/api/led/command", body.toString()));
    }

    public JSONObject roofSpeed(int mph) throws IOException, JSONException {
        return roofCommand("/api/roof/speed", mph);
    }

    public JSONObject roofAuto(int on) throws IOException, JSONException {
        return roofCommand("/api/roof/auto", on);
    }

    public JSONObject roofMode(int mode) throws IOException, JSONException {
        return roofCommand("/api/roof/mode", mode);
    }

    public JSONObject roofConnect() throws IOException, JSONException {
        return new JSONObject(request("POST", "/api/roof/connect", "{}"));
    }

    public JSONObject roofDisconnect() throws IOException, JSONException {
        return new JSONObject(request("POST", "/api/roof/disconnect", "{}"));
    }

    private JSONObject roofCommand(String path, int value) throws IOException, JSONException {
        JSONObject body = new JSONObject();
        body.put("value", value);
        return new JSONObject(request("POST", path, body.toString()));
    }

    public JSONObject calibrateImu() throws IOException, JSONException {
        return new JSONObject(request("POST", "/api/calibrate_imu", "{}"));
    }

    /** Clear the stored lifetime MPG and range totals. */
    public JSONObject resetMpg() throws IOException, JSONException {
        return new JSONObject(request("POST", "/api/mpg/reset", "{}"));
    }

    public JSONObject wake() throws IOException, JSONException {
        return new JSONObject(request("POST", "/api/wake", "{}"));
    }

    /**
     * One request, over the first transport that answers.
     *
     * A Refused is rethrown immediately and never causes fallback: the Pi answered, so the
     * transport is fine, and moving to a slower one because a value was out of range would
     * be both wrong and invisible.
     *
     * Synchronized, because more than one caller reaches this at once: the poll loop, the
     * refresh on resume, and the roof refresh each run on their own thread. That was fine
     * while there was one HTTP client per request, but a Bluetooth transport owns one
     * connection for the whole session. Three concurrent calls meant three connectGatt()
     * calls on one peripheral, and Android then refused the next write with status 201
     * (GATT write request busy) because another client still held the connection.
     */
    private synchronized String request(String method, String path, String body) throws IOException {
        if (System.currentTimeMillis() < retryAfter) {
            // Still backing off from a total failure; fail fast rather than re-walking the
            // whole chain on every poll.
            throw new IOException(lastError.isEmpty() ? "Waiting to retry" : lastError);
        }

        dropStaleLinksIfIdle();

        IOException failure = null;

        LinkTransport sticky = active;
        if (sticky != null && sticky.isReady()) {
            try {
                String out = sticky.request(method, path, body);
                retryAfter = 0;
                lastError = "";
                // Recorded here too, not just on the fallback path: this is the common
                // path, and the staleness check and the recency ordering both read it.
                markGood(sticky);
                return out;
            } catch (LinkTransport.Refused e) {
                retryAfter = 0;
                lastError = "";
                markGood(sticky);
                throw e;
            } catch (IOException e) {
                Log.w(TAG, sticky.label() + " failed: " + e);
                sticky.onFailure();
                markBad(sticky);
                active = null;
                failure = e;
            }
        }

        // Prefer transports that are not sitting out a cooldown, then the one that
        // answered most recently. Sorting on recency rather than walking a fixed order is
        // what keeps a Bluetooth hiccup from being answered over the tether's slow
        // connect timeout: the link that was working a second ago is tried first, and the
        // ones that have never worked keep their chain order. If every remaining candidate
        // is cooling down, ignore the cooldowns instead of declaring the Pi unreachable:
        // that is the difference between recovering slowly and staying dead until the app
        // is restarted.
        List<LinkTransport> ready = new ArrayList<>();
        List<LinkTransport> cooling = new ArrayList<>();
        List<LinkTransport> transports = chain;
        for (LinkTransport t : transports) {
            if (t == sticky || !t.isReady()) {
                continue;
            }
            if (allowed(t)) {
                ready.add(t);
            } else {
                cooling.add(t);
            }
        }
        if (ready.isEmpty()) {
            ready.addAll(cooling);
        }
        // List.sort is stable, so transports that have never answered keep their order.
        ready.sort((a, b) -> Long.compare(lastGoodAt(b), lastGoodAt(a)));

        // Every ready transport is attempted once. Each transport already bounds its own
        // call (HTTP connect, SPP's 6 s connect timeout, BLE's 9 s open budget). A single
        // shared deadline expired while SPP was still paying its timeout and then skipped
        // BLE - the transport that works when the Pi has no SDP record. The per-transport
        // cooldowns above are what stop a failing walk from hammering the stack.
        for (LinkTransport t : ready) {
            try {
                String out = t.request(method, path, body);
                active = t;
                retryAfter = 0;
                lastError = "";
                markGood(t);
                return out;
            } catch (LinkTransport.Refused e) {
                // It answered, so it works. Remember it and let the refusal through.
                active = t;
                retryAfter = 0;
                lastError = "";
                markGood(t);
                throw e;
            } catch (IOException e) {
                Log.w(TAG, t.label() + " failed: " + e);
                t.onFailure();
                markBad(t);
                if (failure == null) {
                    failure = e;
                }
            }
        }

        lastError = failure == null
                ? "No way to reach the Pi: " + firstUnavailableReason()
                : failure.getMessage();

        // The tether's error is always the one reported, because the tether is first in
        // the chain and its exception is therefore the first failure recorded. On a phone
        // that is simply not tethered, that message says "failed to connect to
        // 192.168.42.100 after 1500ms" and buries the fact that Bluetooth has no paired Pi
        // to fall back on, which is the one thing the user could act on.
        String btWhy = bluetoothUnavailableReason();
        if (!btWhy.isEmpty()) {
            lastError = lastError + " | Bluetooth: " + btWhy;
        }

        Log.w(TAG, "no transport reached the Pi; last error: " + lastError);

        // Escalate. Consecutive total failures mean the Pi is genuinely away, and retrying
        // it every couple of seconds is what makes the Bluetooth stack stop accepting
        // connections.
        int streak = ++failStreak;
        long backoff = FAIL_BACKOFF_MIN_MS << Math.min(streak - 1, 4);
        if (backoff > FAIL_BACKOFF_MAX_MS) {
            backoff = FAIL_BACKOFF_MAX_MS;
        }
        retryAfter = System.currentTimeMillis() + backoff;
        throw failure != null ? failure : new IOException(lastError);
    }

    /**
     * Release the Bluetooth connections when the link has gone unproven for a long time.
     *
     * Called at the top of every request, so it only ever runs on the thread that is
     * about to use the link, never behind another caller's back. The tether is left alone:
     * it opens a connection per request and holds nothing.
     */
    private void dropStaleLinksIfIdle() {
        long last = lastSuccessAt;
        long idle = System.currentTimeMillis() - last;
        if (last == 0 || idle < STALE_LINK_MS) {
            return;
        }
        active = null;
        lastSuccessAt = System.currentTimeMillis();
        for (LinkTransport t : chain) {
            if (t instanceof HttpTransport) {
                continue;
            }
            try {
                t.close();
            } catch (Exception ignored) {
                // Closing a possibly dead transport is never worth failing over.
            }
        }
        Log.d(TAG, "dropped idle Bluetooth connections after " + (idle / 1000)
                + "s without a reply");
    }

    private String firstUnavailableReason() {
        for (LinkTransport t : chain) {
            String why = t.unavailableReason();
            if (!why.isEmpty()) {
                return why;
            }
        }
        return "nothing is configured";
    }

    /**
     * Why Bluetooth cannot help right now, or "" if it can.
     *
     * Only consulted when every transport has already failed, so it never costs anything
     * on the working path.
     */
    private String bluetoothUnavailableReason() {
        for (LinkTransport t : chain) {
            if (t instanceof HttpTransport) {
                continue;
            }
            if (!t.isReady()) {
                String why = t.unavailableReason();
                if (!why.isEmpty()) {
                    return why;
                }
            }
        }
        return "";
    }
}
