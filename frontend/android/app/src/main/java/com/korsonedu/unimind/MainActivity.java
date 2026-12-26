package com.korsonedu.unimind;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Intent;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.MediaStore.Images.Media;
import android.util.Base64;
import androidx.activity.result.ActivityResult;
import androidx.core.content.FileProvider;
import androidx.core.splashscreen.SplashScreen;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.util.ArrayList;

public class MainActivity extends BridgeActivity {
    @CapacitorPlugin(name = "MessageShare")
    public static class MessageShare extends Plugin {
        private byte[] decode(String image) {
            return Base64.decode(image.substring(image.indexOf(',') + 1), Base64.DEFAULT);
        }

        @PluginMethod
        public void share(PluginCall call) {
            Intent send = new Intent(Intent.ACTION_SEND);
            JSArray images = call.getArray("images");
            try {
                if (images == null) {
                    send.setType("text/plain").putExtra(Intent.EXTRA_TEXT, call.getString("text"));
                } else {
                    ArrayList<Uri> uris = new ArrayList<>();
                    File folder = new File(getContext().getCacheDir(), "shares");
                    folder.mkdirs();
                    File[] old = folder.listFiles();
                    if (old != null) {
                        for (File file : old) {
                            if (file.lastModified() < System.currentTimeMillis() - 86400000L) file.delete();
                        }
                    }
                    for (int i = 0; i < images.length(); i++) {
                        File file = File.createTempFile("UniMind-" + (i + 1) + "-", ".png", folder);
                        try (FileOutputStream output = new FileOutputStream(file)) {
                            output.write(decode(images.optString(i)));
                        }
                        uris.add(FileProvider.getUriForFile(getContext(), getContext().getPackageName() + ".fileprovider", file));
                    }
                    send.setType("image/png").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                    if (uris.size() == 1) send.putExtra(Intent.EXTRA_STREAM, uris.get(0));
                    else send.setAction(Intent.ACTION_SEND_MULTIPLE).putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris);
                }
                getActivity().startActivity(Intent.createChooser(send, null));
                call.resolve();
            } catch (IOException | RuntimeException e) {
                call.reject("Could not share message", e);
            }
        }

        @PluginMethod
        public void save(PluginCall call) {
            String name = "UniMind-" + System.currentTimeMillis() + ".png";
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
                Intent picker = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                    .setType("image/png").putExtra(Intent.EXTRA_TITLE, name);
                startActivityForResult(call, picker, "saveDocument");
                return;
            }
            ContentResolver resolver = getContext().getContentResolver();
            ContentValues values = new ContentValues();
            values.put(Media.DISPLAY_NAME, name);
            values.put(Media.MIME_TYPE, "image/png");
            values.put(Media.RELATIVE_PATH, "Pictures/UniMind");
            values.put(Media.IS_PENDING, 1);
            Uri uri = null;
            try {
                uri = resolver.insert(Media.EXTERNAL_CONTENT_URI, values);
                if (uri == null) throw new IOException();
                writeImage(uri, call);
                values.clear();
                values.put(Media.IS_PENDING, 0);
                if (resolver.update(uri, values, null, null) != 1) throw new IOException();
                call.resolve(new JSObject().put("saved", true));
            } catch (IOException | RuntimeException e) {
                if (uri != null) resolver.delete(uri, null, null);
                call.reject("Could not save image", e);
            }
        }

        private void writeImage(Uri uri, PluginCall call) throws IOException {
            try (OutputStream output = getContext().getContentResolver().openOutputStream(uri)) {
                output.write(decode(call.getString("image")));
            }
        }

        @ActivityCallback
        private void saveDocument(PluginCall call, ActivityResult result) {
            if (call == null) return;
            if (result.getResultCode() != Activity.RESULT_OK || result.getData() == null) {
                call.resolve(new JSObject().put("saved", false));
                return;
            }
            try {
                writeImage(result.getData().getData(), call);
                call.resolve(new JSObject().put("saved", true));
            } catch (IOException | RuntimeException e) {
                call.reject("Could not save image", e);
            }
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        SplashScreen.installSplashScreen(this);
        registerPlugin(MessageShare.class);
        registerPlugin(NoteFilesPlugin.class);
        registerPlugin(ModelKeyPlugin.class);
        super.onCreate(savedInstanceState);
    }
}
