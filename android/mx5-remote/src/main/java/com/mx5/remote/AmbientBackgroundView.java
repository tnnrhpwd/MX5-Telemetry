package com.mx5.remote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.LinearGradient;
import android.graphics.Matrix;
import android.graphics.Paint;
import android.graphics.RadialGradient;
import android.graphics.Shader;
import android.provider.Settings;
import android.view.View;

/**
 * The animated ground behind the app, borrowed from the portfolio app's vibrant
 * editorial language: a scheme-tinted gradient field with three slow-drifting light
 * pools. It replaces the flat page colour so the translucent glass panes and tiles have
 * something to sit on.
 *
 * Three shaders moved with a matrix, redrawn around 30fps. Respects the system animator
 * scale just like the drawer and page transitions: with animations off it paints one
 * still frame and stops scheduling.
 */
public class AmbientBackgroundView extends View {

    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Matrix matrix = new Matrix();
    private final RadialGradient[] orbs = new RadialGradient[3];
    private final Palette palette;
    private LinearGradient ground;
    private int width;
    private int height;
    private boolean running;
    private long startedNs;

    private final Runnable frame = new Runnable() {
        @Override
        public void run() {
            if (!running) {
                return;
            }
            invalidate();
            postDelayed(this, 33);
        }
    };

    public AmbientBackgroundView(Context c, Palette p) {
        super(c);
        palette = p;
        setImportantForAccessibility(IMPORTANT_FOR_ACCESSIBILITY_NO);
    }

    private boolean reduceMotion() {
        try {
            return Settings.Global.getFloat(getContext().getContentResolver(),
                    Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f;
        } catch (RuntimeException ignored) {
            return false;
        }
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        width = w;
        height = h;
        if (w <= 0 || h <= 0) {
            return;
        }
        ground = new LinearGradient(0f, 0f, w, h,
                new int[]{palette.groundTop(), palette.page, palette.groundBottom()},
                new float[]{0f, 0.50f, 1f}, Shader.TileMode.CLAMP);

        float max = Math.max(w, h);
        float[] radii = {0.86f, 0.72f, 0.80f};
        float[] strength = palette.dark
                ? new float[]{0.44f, 0.34f, 0.26f}
                : new float[]{0.30f, 0.26f, 0.20f};
        for (int i = 0; i < orbs.length; i++) {
            int hue = palette.ambientHue(i);
            orbs[i] = new RadialGradient(0f, 0f, max * radii[i],
                    new int[]{Palette.alpha(hue, strength[i]),
                            Palette.alpha(hue, strength[i] * 0.42f),
                            0x00000000},
                    new float[]{0f, 0.48f, 1f}, Shader.TileMode.CLAMP);
        }
        invalidate();
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        if (reduceMotion()) {
            running = false;
            invalidate();
            return;
        }
        running = true;
        startedNs = System.nanoTime();
        removeCallbacks(frame);
        postDelayed(frame, 33);
    }

    @Override
    protected void onDetachedFromWindow() {
        running = false;
        removeCallbacks(frame);
        super.onDetachedFromWindow();
    }

    @Override
    protected void onDraw(Canvas canvas) {
        super.onDraw(canvas);
        if (ground == null || width <= 0 || height <= 0) {
            return;
        }
        paint.setShader(ground);
        canvas.drawRect(0f, 0f, width, height, paint);

        float t = running ? (System.nanoTime() - startedNs) / 1_000_000_000f : 1.7f;
        float[] cx = {
                (float) (0.16f + 0.09f * Math.sin(t * 0.23f)),
                (float) (0.86f + 0.08f * Math.cos(t * 0.19f)),
                (float) (0.52f + 0.14f * Math.sin(t * 0.15f + 1.2f))
        };
        float[] cy = {
                (float) (0.12f + 0.08f * Math.cos(t * 0.21f)),
                (float) (0.30f + 0.10f * Math.sin(t * 0.17f)),
                (float) (0.90f + 0.06f * Math.cos(t * 0.20f))
        };
        for (int i = 0; i < orbs.length; i++) {
            if (orbs[i] == null) {
                continue;
            }
            matrix.setTranslate(width * cx[i], height * cy[i]);
            orbs[i].setLocalMatrix(matrix);
            paint.setShader(orbs[i]);
            canvas.drawRect(0f, 0f, width, height, paint);
        }
        paint.setShader(null);
    }
}
