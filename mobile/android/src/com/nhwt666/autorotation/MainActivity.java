package com.nhwt666.autorotation;

import android.app.Activity;
import android.content.SharedPreferences;
import android.os.Bundle;
import android.text.InputType;
import android.view.View;
import android.view.Window;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;

/** Minimal WebView client for the Auto Rotation Global dashboard (PC server). */
public class MainActivity extends Activity implements View.OnClickListener {
    private WebView web;
    private EditText urlBox;
    private SharedPreferences prefs;

    @Override protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences("autoration", MODE_PRIVATE);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setFitsSystemWindows(true);

        LinearLayout bar = new LinearLayout(this);
        bar.setOrientation(LinearLayout.HORIZONTAL);
        bar.setPadding(14, 12, 14, 12);

        urlBox = new EditText(this);
        urlBox.setSingleLine(true);
        urlBox.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        urlBox.setHint("http://192.168.1.10:8765/");
        urlBox.setTextSize(14);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        urlBox.setLayoutParams(lp);

        Button go = new Button(this);
        go.setText("Connect");
        go.setOnClickListener(this);
        bar.addView(urlBox);
        bar.addView(go);

        web = new WebView(this);
        web.setLayoutParams(new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT));
        WebSettings ws = web.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setAllowFileAccess(false);
        ws.setMediaPlaybackRequiresUserGesture(false);
        web.setWebViewClient(new WebViewClient());

        root.addView(bar);
        root.addView(web);
        setContentView(root);

        String saved = prefs.getString("url", "http://10.0.2.2:8765/");
        urlBox.setText(saved);
        loadUrl();
    }

    @Override public void onClick(View v) {
        loadUrl();
    }

    private void loadUrl() {
        String u = urlBox.getText().toString().trim();
        if (u.isEmpty()) return;
        if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://" + u;
        if (!u.endsWith("/")) u = u + "/";
        urlBox.setText(u);
        prefs.edit().putString("url", u).apply();
        web.loadUrl(u);
    }

    @Override public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack(); else super.onBackPressed();
    }
}