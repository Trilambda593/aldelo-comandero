package com.aldelo.comandero;

import android.annotation.SuppressLint;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import androidx.appcompat.app.AppCompatActivity;

public class MainActivity extends AppCompatActivity {

    private static final String PREFS_NAME = "AldeloComanderoPrefs";
    private static final String KEY_SERVER_URL = "server_url";
    private static final String DEFAULT_URL = "http://192.168.100.7:8000";

    private WebView webView;
    private SharedPreferences prefs;
    private TextView cfgBtn;
    private boolean hasLoadError = false;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // Mantener pantalla encendida y modo pantalla completa inmersiva
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        enableImmersiveMode();

        prefs = getSharedPreferences(PREFS_NAME, MODE_PRIVATE);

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

        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                if (!hasLoadError && url != null && (url.startsWith("http://") || url.startsWith("https://"))) {
                    if (cfgBtn != null) cfgBtn.setVisibility(View.GONE);
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    hasLoadError = true;
                    showOfflinePage();
                }
            }

            @Override
            @SuppressWarnings("deprecation")
            public void onReceivedError(WebView view, int errorCode, String description, String failingUrl) {
                hasLoadError = true;
                showOfflinePage();
            }
        });

        root.addView(webView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
        ));

        // Botón flotante discreto (solo visible cuando no hay conexión con el servidor)
        cfgBtn = new TextView(this);
        cfgBtn.setText("⚙");
        cfgBtn.setTextSize(16);
        cfgBtn.setTextColor(Color.argb(180, 255, 255, 255));
        cfgBtn.setGravity(Gravity.CENTER);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(Color.argb(140, 15, 23, 42));
        bg.setCornerRadius(24f);
        bg.setStroke(1, Color.argb(140, 148, 163, 184));
        cfgBtn.setBackground(bg);
        cfgBtn.setVisibility(View.GONE);

        int sizePx = (int) (36 * getResources().getDisplayMetrics().density);
        int marginPx = (int) (8 * getResources().getDisplayMetrics().density);
        FrameLayout.LayoutParams btnParams = new FrameLayout.LayoutParams(sizePx, sizePx);
        btnParams.gravity = Gravity.BOTTOM | Gravity.START;
        btnParams.setMargins(marginPx, 0, 0, marginPx);
        cfgBtn.setOnClickListener(v -> showServerConfigDialog(false));
        root.addView(cfgBtn, btnParams);

        setContentView(root);

        String savedUrl = prefs.getString(KEY_SERVER_URL, "");
        if (savedUrl == null || savedUrl.trim().isEmpty()) {
            cfgBtn.setVisibility(View.VISIBLE);
            showServerConfigDialog(true);
        } else {
            loadServerUrl(savedUrl);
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
        return url;
    }

    private void loadServerUrl(String url) {
        hasLoadError = false;
        if (cfgBtn != null) cfgBtn.setVisibility(View.GONE);
        webView.loadUrl(normalizeUrl(url));
    }

    private void showOfflinePage() {
        if (cfgBtn != null) cfgBtn.setVisibility(View.VISIBLE);
        String currentUrl = prefs.getString(KEY_SERVER_URL, DEFAULT_URL);
        String html = "<html><body style='background:#0b1320;color:#fff;font-family:sans-serif;"
                + "display:flex;flex-direction:column;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center;padding:20px;'>"
                + "<h2 style='color:#ff5252;margin-bottom:8px;'>Sin conexión con Aldelo POS</h2>"
                + "<p style='color:#cbd5e1;font-size:15px;'>No se pudo conectar a: <b>" + currentUrl + "</b></p>"
                + "<p style='color:#94a3b8;font-size:13px;'>Verifique que la tablet esté en el mismo Wi-Fi y que la PC servidor esté encendida.</p>"
                + "<div style='margin-top:20px;'>"
                + "<button onclick='location.href=\"" + currentUrl + "\"' style='background:#00c853;color:#000;font-weight:bold;border:none;padding:14px 28px;border-radius:8px;font-size:16px;'>Reintentar</button>"
                + "</div>"
                + "<p style='color:#64748b;font-size:12px;margin-top:24px;'>Toque el ícono ⚙ abajo a la izquierda para cambiar la IP del servidor.</p>"
                + "</body></html>";
        webView.loadDataWithBaseURL(null, html, "text/html", "UTF-8", null);
    }

    private void showServerConfigDialog(boolean isFirstRun) {
        String currentUrl = prefs.getString(KEY_SERVER_URL, DEFAULT_URL);

        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (20 * getResources().getDisplayMetrics().density);
        layout.setPadding(pad, pad / 2, pad, pad / 2);

        TextView label = new TextView(this);
        label.setText("Ingrese la dirección IP de la PC servidor Aldelo\n(Ejemplo: 192.168.100.7:8000):");
        label.setTextSize(14);
        layout.addView(label);

        final EditText input = new EditText(this);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(currentUrl);
        input.setSelectAllOnFocus(true);
        layout.addView(input);

        AlertDialog.Builder builder = new AlertDialog.Builder(this)
                .setTitle("Servidor Aldelo")
                .setView(layout)
                .setCancelable(!isFirstRun)
                .setPositiveButton("Conectar", (dialog, which) -> {
                    String normalized = normalizeUrl(input.getText().toString());
                    prefs.edit().putString(KEY_SERVER_URL, normalized).apply();
                    Toast.makeText(this, "Conectando a " + normalized, Toast.LENGTH_SHORT).show();
                    loadServerUrl(normalized);
                    enableImmersiveMode();
                });

        if (!isFirstRun) {
            builder.setNeutralButton("Recargar", (dialog, which) -> {
                webView.reload();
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
