package com.aldelo.comandero;

import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.annotation.Nullable;
import androidx.appcompat.app.AppCompatActivity;
import androidx.webkit.WebViewAssetLoader;

public class MainActivity extends AppCompatActivity {

    private static final String PREFS_NAME = "AldeloComanderoPrefs";
    private static final String KEY_SERVER_URL = "server_url";
    private static final String DEFAULT_URL = "http://192.168.100.7:8000";

    // Se sirve con HTTP local virtual para evitar bloqueos de Mixed Content / PNA
    // al llamar a la API LAN http://<IP>:<PUERTO>/api/...
    private static final String LOCAL_APP_URL = "http://appassets.androidplatform.net/static/index.html";

    private WebView webView;
    private SharedPreferences prefs;
    private TextView cfgBtn;
    private WebViewAssetLoader assetLoader;

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Mantener pantalla encendida y modo pantalla completa inmersiva
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        enableImmersiveMode();

        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);

        // Cargador de assets locales empaquetados dentro del APK (0 tráfico Wi-Fi para la UI)
        WebViewAssetLoader.AssetsPathHandler assetsHandler = new WebViewAssetLoader.AssetsPathHandler(this);
        WebViewAssetLoader.PathHandler staticFallbackHandler = path -> {
            WebResourceResponse res = assetsHandler.handle("static/" + path);
            if (res != null) return res;
            return assetsHandler.handle(path);
        };

        assetLoader = new WebViewAssetLoader.Builder()
                .setHttpAllowed(true)
                .addPathHandler("/static/", path -> assetsHandler.handle("static/" + path))
                .addPathHandler("/img/", path -> assetsHandler.handle("static/img/" + path))
                .addPathHandler("/css/", path -> assetsHandler.handle("static/css/" + path))
                .addPathHandler("/js/", path -> assetsHandler.handle("static/js/" + path))
                .addPathHandler("/", staticFallbackHandler)
                .build();

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);

        // WebView principal
        webView = new WebView(this);
        webView.setBackgroundColor(Color.BLACK);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(true);
        settings.setBuiltInZoomControls(false);
        settings.setDisplayZoomControls(false);
        settings.setSupportZoom(false);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        settings.setCacheMode(WebSettings.LOAD_DEFAULT);

        webView.addJavascriptInterface(new AndroidBridge(), "AndroidBridge");
        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {
            @Nullable
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri != null && "appassets.androidplatform.net".equalsIgnoreCase(uri.getHost())) {
                    return assetLoader.shouldInterceptRequest(uri);
                }
                return super.shouldInterceptRequest(view, request);
            }
        });

        root.addView(webView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
        ));

        // Botón flotante discreto para cambiar IP/host del microservicio en cualquier momento
        cfgBtn = new TextView(this);
        cfgBtn.setText("⚙");
        cfgBtn.setTextSize(15);
        cfgBtn.setTextColor(Color.argb(170, 255, 255, 255));
        cfgBtn.setGravity(Gravity.CENTER);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.argb(110, 15, 23, 42));
        bg.setCornerRadius(24f);
        bg.setStroke(1, Color.argb(110, 148, 163, 184));
        cfgBtn.setBackground(bg);

        int sizePx = (int) (34 * getResources().getDisplayMetrics().density);
        int marginPx = (int) (8 * getResources().getDisplayMetrics().density);
        FrameLayout.LayoutParams btnParams = new FrameLayout.LayoutParams(sizePx, sizePx);
        btnParams.gravity = Gravity.BOTTOM | Gravity.START;
        btnParams.setMargins(marginPx, 0, 0, marginPx);
        cfgBtn.setOnClickListener(v -> showServerConfigDialog(false));
        root.addView(cfgBtn, btnParams);

        setContentView(root);

        // Cargar la interfaz local desde el APK inmediatamente
        String savedUrl = prefs.getString(KEY_SERVER_URL, "");
        loadLocalUi();
        if (savedUrl == null || savedUrl.trim().isEmpty()) {
            showServerConfigDialog(true);
        }
    }

    private class AndroidBridge {
        @JavascriptInterface
        public String getServerUrl() {
            String saved = prefs.getString(KEY_SERVER_URL, DEFAULT_URL);
            return normalizeUrl(saved);
        }

        @JavascriptInterface
        public boolean isNativeApp() {
            return true;
        }

        @JavascriptInterface
        public void openServerConfig() {
            runOnUiThread(() -> showServerConfigDialog(false));
        }
    }

    private void enableImmersiveMode() {
        View decor = getWindow().getDecorView();
        decor.setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                        | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_FULLSCREEN
        );
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            enableImmersiveMode();
        }
    }

    private String normalizeUrl(String input) {
        String url = input == null ? "" : input.trim();
        if (url.isEmpty()) return DEFAULT_URL;
        if (!url.startsWith("http://") && !url.startsWith("https://")) {
            url = "http://" + url;
        }
        if (!url.matches(".*:\\d+(/.*)?$")) {
            url = url + ":8000";
        }
        while (url.endsWith("/")) {
            url = url.substring(0, url.length() - 1);
        }
        return url;
    }

    private void loadLocalUi() {
        webView.loadUrl(LOCAL_APP_URL);
    }

    private void applyServerUrlToWebView(String normalizedUrl) {
        String escaped = normalizedUrl.replace("\\", "\\\\").replace("'", "\\'");
        webView.evaluateJavascript(
                "if (window.aldeloSetApiBase) { window.aldeloSetApiBase('" + escaped + "', true); }",
                null
        );
    }

    private void showServerConfigDialog(boolean isFirstRun) {
        String currentUrl = prefs.getString(KEY_SERVER_URL, DEFAULT_URL);

        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (20 * getResources().getDisplayMetrics().density);
        layout.setPadding(pad, pad / 2, pad, pad / 2);

        TextView label = new TextView(this);
        label.setText("IP o Host del microservicio / servidor Aldelo\n(Ejemplo: 192.168.100.7:8000 o pos-servidor:8000):");
        label.setTextSize(14);
        layout.addView(label);

        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(currentUrl);
        input.setSelectAllOnFocus(true);
        layout.addView(input);

        AlertDialog.Builder builder = new AlertDialog.Builder(this)
                .setTitle("Servidor Aldelo (API)")
                .setView(layout)
                .setCancelable(!isFirstRun)
                .setPositiveButton("Guardar y Sincronizar", (dialog, which) -> {
                    String normalized = normalizeUrl(input.getText().toString());
                    prefs.edit().putString(KEY_SERVER_URL, normalized).apply();
                    Toast.makeText(this, "Servidor configurado: " + normalized, Toast.LENGTH_SHORT).show();
                    applyServerUrlToWebView(normalized);
                    enableImmersiveMode();
                });

        if (!isFirstRun) {
            builder.setNeutralButton("Sincronizar Menú", (dialog, which) -> {
                webView.evaluateJavascript(
                        "if (window.aldeloSyncCatalog) { window.aldeloSyncCatalog(true); }",
                        null
                );
                enableImmersiveMode();
            });
            builder.setNegativeButton("Cancelar", (dialog, which) -> enableImmersiveMode());
        }

        builder.show();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        }
        // Evitar cierre accidental durante la toma de comandas
    }
}
