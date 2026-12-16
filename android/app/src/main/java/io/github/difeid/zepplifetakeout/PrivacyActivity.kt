package io.github.difeid.zepplifetakeout

import android.app.Activity
import android.os.Bundle
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat

/** Shown by Health Connect when the user asks how the app uses health data. */
class PrivacyActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val pad = (16 * resources.displayMetrics.density).toInt()
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(TextView(context).apply {
                textSize = 16f
                text = getString(R.string.privacy)
                setPadding(0, 0, 0, pad)
            })
            addView(TextView(context).apply {
                textSize = 12f
                alpha = 0.6f
                text = getString(R.string.disclaimer)
            })
        }
        val root = ScrollView(this).apply { addView(column) }
        // Keep the text clear of the status bar and navigation bar (edge-to-edge on Android 15+).
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, insets ->
            val bars = insets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            v.setPadding(pad + bars.left, pad + bars.top, pad + bars.right, pad + bars.bottom)
            WindowInsetsCompat.CONSUMED
        }
        setContentView(root)
    }
}
