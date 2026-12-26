package com.korsonedu.unimind;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.Intent;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;
import androidx.core.content.FileProvider;
import java.io.File;
import java.util.HashSet;
import java.util.Set;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import androidx.activity.result.ActivityResult;
import com.getcapacitor.JSObject;
import com.getcapacitor.JSArray;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.ActivityCallback;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

@CapacitorPlugin(name = "NoteFiles")
public class NoteFilesPlugin extends Plugin {
    private static final int LIMIT = 8 * 1024 * 1024;
    private static final int ACCESS = Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION;
    private static final String NOTE = ".+ \\[[1-9][0-9]*\\]\\.md";
    private final Map<String, Uri> files = new HashMap<>();
    private String listedDirectory;

    private Uri selected(String scope) {
        String saved = getContext().getSharedPreferences("noteTrees", 0).getString(scope, null);
        return saved == null ? null : Uri.parse(saved);
    }

    private String downloads(String scope) {
        return Environment.DIRECTORY_DOWNLOADS + "/UniMind/" + scope + "/";
    }

    private File legacy(String scope) throws IOException {
        File root = getContext().getExternalFilesDir(Environment.DIRECTORY_DOCUMENTS);
        if (root == null) throw new IOException();
        File dir = new File(root, scope);
        if (!dir.isDirectory() && !dir.mkdirs()) throw new IOException();
        return dir;
    }

    private JSObject location(String scope, Uri folder) throws IOException {
        String path;
        if (folder != null) path = DocumentsContract.getDocumentId(folder);
        else if (Build.VERSION.SDK_INT >= 29) path = downloads(scope);
        else path = legacy(scope).getAbsolutePath();
        return new JSObject().put("path", path).put("isDefault", folder == null)
            .put("directory", folder == null ? scope : folder.toString());
    }

    @PluginMethod
    public void run(PluginCall call) {
        String scope = call.getString("scope", "");
        if (!scope.matches("UniMind-[1-9][0-9]*-[a-f0-9]{12}")) {
            call.reject("无效笔记目录");
            return;
        }
        String action = call.getString("action", "");
        Uri folder = selected(scope);
        try {
            if ("choose".equals(action)) {
                Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
                picker.addFlags(ACCESS | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
                startActivityForResult(call, picker, "onTree");
                return;
            }
            if ("reset".equals(action)) {
                JSArray copied = changeFolder(scope, null);
                call.resolve(location(scope, null).put("copied", copied));
                return;
            }
            JSObject info = location(scope, folder);
            if ("location".equals(action)) {
                call.resolve(info);
            } else if ("open".equals(action)) {
                Intent view;
                if (folder == null && Build.VERSION.SDK_INT >= 29) {
                    view = new Intent(android.app.DownloadManager.ACTION_VIEW_DOWNLOADS);
                } else {
                    Uri uri = folder != null ? folder : FileProvider.getUriForFile(getContext(),
                        getContext().getPackageName() + ".fileprovider", legacy(scope));
                    view = new Intent(Intent.ACTION_VIEW).setDataAndType(uri, Document.MIME_TYPE_DIR)
                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
                }
                getActivity().startActivity(view);
                call.resolve();
            } else if ("list".equals(action)) {
                listedDirectory = null;
                files.clear();
                JSObject stamps = list(scope, folder, files);
                listedDirectory = info.getString("directory");
                call.resolve(info.put("files", stamps));
            } else {
                String name = call.getString("name", "");
                if (!info.getString("directory").equals(listedDirectory) || !listedDirectory.equals(call.getString("directory"))
                    || !name.matches(NOTE) || name.contains("/")) throw new IOException();
                Uri file = files.get(name);
                if ("read".equals(action) && file != null) {
                    call.resolve(new JSObject().put("text", read(file)));
                    return;
                }
                if (!"write".equals(action) || call.getString("text") == null) throw new IOException();
                String previous = call.getString("previous");
                if (file == null ? previous != null : !read(file).equals(previous)) throw new IOException();
                files.put(name, write(scope, folder, name, file, call.getString("text")));
                call.resolve();
            }
        } catch (Exception e) {
            call.reject("无法访问笔记文件");
        }
    }

    private JSObject list(String scope, Uri folder, Map<String, Uri> entries) throws IOException {
        if (folder != null) return children(folder, entries, false);
        JSObject stamps = new JSObject();
        if (Build.VERSION.SDK_INT < 29) {
            File[] items = legacy(scope).listFiles();
            if (items == null) throw new IOException();
            for (File item : items) {
                if (!item.isFile() || !item.getName().matches(NOTE)) continue;
                entries.put(item.getName(), Uri.fromFile(item));
                stamps.put(item.getName(), item.lastModified() + ":" + item.length());
            }
            return stamps;
        }
        Uri collection = MediaStore.Downloads.EXTERNAL_CONTENT_URI;
        String[] columns = {"_id", "_display_name", "date_modified", "_size"};
        try (Cursor c = getContext().getContentResolver().query(collection, columns, "relative_path = ?",
                new String[]{downloads(scope)}, null)) {
            if (c == null) throw new IOException();
            while (c.moveToNext()) {
                String name = c.getString(1);
                if (name == null || !name.matches(NOTE)) continue;
                entries.put(name, ContentUris.withAppendedId(collection, c.getLong(0)));
                stamps.put(name, c.getLong(0) + ":" + c.getLong(2) + ":" + c.getLong(3));
            }
        }
        return stamps;
    }

    private Uri write(String scope, Uri folder, String name, Uri file, String text) throws IOException {
        byte[] bytes = text.getBytes(StandardCharsets.UTF_8);
        if (bytes.length > LIMIT) throw new IOException();
        ContentResolver resolver = getContext().getContentResolver();
        boolean publish = file == null && folder == null && Build.VERSION.SDK_INT >= 29;
        if (file == null) {
            if (folder != null) file = DocumentsContract.createDocument(resolver, folder, "text/markdown", name);
            else if (Build.VERSION.SDK_INT >= 29) {
                ContentValues values = new ContentValues();
                values.put(MediaStore.MediaColumns.DISPLAY_NAME, name);
                values.put(MediaStore.MediaColumns.MIME_TYPE, "text/markdown");
                values.put(MediaStore.MediaColumns.RELATIVE_PATH, downloads(scope));
                values.put(MediaStore.MediaColumns.IS_PENDING, 1);
                file = resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
            } else {
                File item = new File(legacy(scope), name);
                if (!item.createNewFile()) throw new IOException();
                file = Uri.fromFile(item);
            }
        }
        if (file == null) throw new IOException();
        try (OutputStream out = resolver.openOutputStream(file, "rwt")) {
            if (out == null) throw new IOException();
            out.write(bytes);
        }
        if (publish) {
            ContentValues values = new ContentValues();
            values.put(MediaStore.MediaColumns.IS_PENDING, 0);
            if (resolver.update(file, values, null, null) != 1) throw new IOException();
        }
        return file;
    }

    private JSArray changeFolder(String scope, Uri destination) throws IOException {
        JSArray copied = new JSArray();
        Uri old = selected(scope);
        if (java.util.Objects.equals(old, destination)) return copied;
        Map<String, Uri> source = new HashMap<>(), target = new HashMap<>();
        list(scope, destination, target);
        try {
            list(scope, old, source);
        } catch (SecurityException | java.io.FileNotFoundException unavailable) {
            // A revoked tree must not prevent the user choosing a new one.
            source.clear();
        }
        Set<String> ids = new HashSet<>();
        for (String name : target.keySet()) ids.add(name.substring(name.lastIndexOf('[')));
        for (Map.Entry<String, Uri> entry : source.entrySet()) {
            String name = entry.getKey();
            if (ids.add(name.substring(name.lastIndexOf('[')))) {
                write(scope, destination, name, null, read(entry.getValue()));
                copied.put(name);
            }
        }
        if (!getContext().getSharedPreferences("noteTrees", 0).edit()
                .putString(scope, destination == null ? null : destination.toString()).commit()) throw new IOException();
        listedDirectory = null;
        files.clear();
        return copied;
    }

    @ActivityCallback
    private void onTree(PluginCall call, ActivityResult result) {
        if (call == null) return;
        Intent data = result.getData();
        getBridge().execute(() -> {
            String scope = call.getString("scope");
            try {
                if (result.getResultCode() == Activity.RESULT_OK && data != null && data.getData() != null) {
                    Uri tree = data.getData();
                    ContentResolver resolver = getContext().getContentResolver();
                    resolver.takePersistableUriPermission(tree, ACCESS);
                    Uri parent = DocumentsContract.buildDocumentUriUsingTree(tree, DocumentsContract.getTreeDocumentId(tree));
                    Map<String, Uri> folders = new HashMap<>();
                    children(parent, folders, true);
                    Uri folder = folders.get(scope);
                    if (folder == null) folder = DocumentsContract.createDocument(resolver, parent, Document.MIME_TYPE_DIR, scope);
                    if (folder == null) throw new IOException();
                    JSArray copied = changeFolder(scope, folder);
                    call.resolve(location(scope, folder).put("copied", copied));
                    return;
                }
                call.resolve(location(scope, selected(scope)));
            } catch (Exception e) {
                call.reject("无法关联笔记目录");
            }
        });
    }

    private JSObject children(Uri parent, Map<String, Uri> entries, boolean folders) throws IOException {
        Uri uri = DocumentsContract.buildChildDocumentsUriUsingTree(parent, DocumentsContract.getDocumentId(parent));
        String[] columns = {Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_LAST_MODIFIED,
                            Document.COLUMN_SIZE, Document.COLUMN_MIME_TYPE};
        JSObject stamps = new JSObject();
        try (Cursor c = getContext().getContentResolver().query(uri, columns, null, null, null)) {
            if (c == null) throw new IOException();
            while (c.moveToNext()) {
                String name = c.getString(1);
                if (name == null) continue;
                if (!folders) {
                    if (name.contains("/") || !name.matches(NOTE) || Document.MIME_TYPE_DIR.equals(c.getString(4))) continue;
                    stamps.put(name, c.getString(0) + ":" + c.getLong(2) + ":" + c.getLong(3));
                } else if (!Document.MIME_TYPE_DIR.equals(c.getString(4))) continue;
                entries.put(name, DocumentsContract.buildDocumentUriUsingTree(parent, c.getString(0)));
            }
        }
        return stamps;
    }

    private String read(Uri file) throws IOException {
        try (InputStream in = getContext().getContentResolver().openInputStream(file)) {
            if (in == null) throw new IOException();
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            int count;
            while ((count = in.read(buffer)) != -1) {
                if (out.size() + count > LIMIT) throw new IOException();
                out.write(buffer, 0, count);
            }
            return StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(out.toByteArray())).toString();
        }
    }
}
