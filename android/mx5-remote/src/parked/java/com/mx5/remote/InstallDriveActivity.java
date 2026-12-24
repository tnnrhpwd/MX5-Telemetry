package com.mx5.remote;

import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.widget.Toast;

import java.io.File;
import java.util.List;

/**
 * Hands the staged MX5 Drive APK to the phone's system package installer with
 * Google Play install attribution.
 *
 * Android Auto refuses a Car App Library app unless its install source traces to
 * Play, and the "Unknown sources" toggle does not cover templated apps. A plain
 * `adb install` is attributed to com.android.shell. Launching the system installer
 * with ACTION_INSTALL_PACKAGE and these extras makes the installer the initiator
 * while recording com.android.vending as the installer package. The user confirms
 * the normal Android install/update prompt once.
 *
 * Push-hardware.ps1 runs this after copying mx5-drive.apk into this app's external
 * files directory (Android/data/com.mx5.remote/files/install/mx5-drive.apk).
 */
public final class InstallDriveActivity extends Activity {
    private static final int REQUEST_INSTALL = 1;
    private static final String VENDING = "com.android.vending";

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (state != null) return;

        try {
            File expected = new File(getExternalFilesDir("install"), StagedApkProvider.FILE_NAME);
            if (!expected.isFile()) {
                Toast.makeText(this, "MX5 Drive APK is not staged", Toast.LENGTH_LONG).show();
                finish();
                return;
            }

            Uri uri = StagedApkProvider.uriFor();
            Intent probe = installerIntent(uri);
            List<ResolveInfo> handlers = getPackageManager()
                    .queryIntentActivities(probe, PackageManager.MATCH_DEFAULT_ONLY);
            for (ResolveInfo info : handlers) {
                String pkg = info.activityInfo.packageName;
                try {
                    grantUriPermission(pkg, uri, Intent.FLAG_GRANT_READ_URI_PERMISSION);
                } catch (SecurityException ignored) {
                    // The installer will refuse the URI if it cannot read it.
                }
            }

            Intent intent = installerIntent(uri);
            String installer = systemInstaller(handlers);
            if (installer != null) intent.setPackage(installer);
            startActivityForResult(intent, REQUEST_INSTALL);
        } catch (Exception e) {
            Toast.makeText(this, "Could not open the installer: " + e.getMessage(),
                    Toast.LENGTH_LONG).show();
            finish();
        }
    }

    private Intent installerIntent(Uri uri) {
        Intent intent = new Intent(Intent.ACTION_INSTALL_PACKAGE);
        intent.setDataAndType(uri, "application/vnd.android.package-archive");
        intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
        intent.putExtra(Intent.EXTRA_NOT_UNKNOWN_SOURCE, true);
        intent.putExtra(Intent.EXTRA_RETURN_RESULT, true);
        intent.putExtra("android.intent.extra.INSTALLER_PACKAGE_NAME", VENDING);
        intent.putExtra("android.content.pm.extra.VERIFICATION_INSTALLER_PACKAGE", VENDING);
        intent.putExtra("android.intent.extra.INSTALL_REASON", 1);
        intent.putExtra(Intent.EXTRA_REFERRER_NAME, "android-app://" + VENDING);
        intent.putExtra(Intent.EXTRA_REFERRER, Uri.parse("android-app://" + VENDING));
        intent.putExtra("android.intent.extra.ORIGINATING_URI",
                Uri.parse("https://play.google.com/store/apps/details?id=com.mx5.remote.drive"));
        if (Build.VERSION.SDK_INT >= 34) {
            intent.putExtra("android.content.pm.extra.REQUEST_UPDATE_OWNERSHIP", true);
        }
        return intent;
    }

    private static String systemInstaller(List<ResolveInfo> handlers) {
        String[] preferred = {
            "com.google.android.packageinstaller",
            "com.android.packageinstaller"
        };
        for (String name : preferred) {
            for (ResolveInfo info : handlers) {
                String pkg = info.activityInfo.packageName;
                if (name.equals(pkg) || pkg.endsWith(".packageinstaller")) return pkg;
            }
        }
        return null;
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQUEST_INSTALL) return;
        if (resultCode == RESULT_OK) {
            Toast.makeText(this, "MX5 Drive installed", Toast.LENGTH_LONG).show();
        } else {
            Toast.makeText(this, "MX5 Drive install cancelled", Toast.LENGTH_LONG).show();
        }
        finish();
    }
}
