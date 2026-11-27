package com.namastebuddha.nativeapp

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import com.namastebuddha.nativeapp.ui.NativeAppRoot
import com.namastebuddha.nativeapp.ui.NbTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            NbTheme {
                NativeAppRoot(this)
            }
        }
    }
}
