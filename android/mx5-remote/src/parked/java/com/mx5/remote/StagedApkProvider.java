package com.mx5.remote;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;

import java.io.File;
import java.io.FileNotFoundException;

/**
 * Read-only content URI for the MX5 Drive APK staged by push-hardware.ps1.
 *
 * The system package installer needs a content:// URI it can read under a temporary
 * grant. Serving it from this parked-only provider lets the installer run as the
 * system package installer (with Google Play install attribution), which is what
 * Android Auto requires for a Car App Library app.
 */
public final class StagedApkProvider extends ContentProvider {
    public static final String AUTHORITY = "com.mx5.remote.stagedapk";
    public static final String FILE_NAME = "mx5-drive.apk";

    public static Uri uriFor() {
        return Uri.parse("content://" + AUTHORITY + "/apk/" + FILE_NAME);
    }

    @Override
    public boolean onCreate() {
        return true;
    }

    @Override
    public String getType(Uri uri) {
        return "application/vnd.android.package-archive";
    }

    @Override
    public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!("r".equals(mode) || "w".equals(mode))) {
            throw new FileNotFoundException("read-only provider");
        }
        File file = stagedFile();
        if (!file.isFile()) {
            throw new FileNotFoundException("staged APK missing: " + file);
        }
        return ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY);
    }

    @Override
    public Cursor query(Uri uri, String[] projection, String selection,
                        String[] selectionArgs, String sortOrder) {
        return null;
    }

    @Override
    public Uri insert(Uri uri, ContentValues values) {
        throw new UnsupportedOperationException("read-only provider");
    }

    @Override
    public int delete(Uri uri, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("read-only provider");
    }

    @Override
    public int update(Uri uri, ContentValues values, String selection, String[] selectionArgs) {
        throw new UnsupportedOperationException("read-only provider");
    }

    private File stagedFile() {
        return new File(getContext().getExternalFilesDir("install"), FILE_NAME);
    }
}
