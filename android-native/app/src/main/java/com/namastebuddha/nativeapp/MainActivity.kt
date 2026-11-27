package com.namastebuddha.nativeapp

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private val NbGold = Color(0xFFF2B632)
private val NbDark = Color(0xFF0E1116)
private val NbPanel = Color(0xFF171C24)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = NbGold,
                    onPrimary = Color(0xFF201200),
                    background = NbDark,
                    surface = NbPanel,
                    onBackground = Color(0xFFF6F1E6),
                    onSurface = Color(0xFFF6F1E6),
                ),
            ) {
                Surface(modifier = Modifier.fillMaxSize()) {
                    NativeShell()
                }
            }
        }
    }
}

@Composable
private fun NativeShell() {
    Column(
        modifier = Modifier
            .fillMaxSize()
            .background(NbDark)
            .padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            text = "Namaste Buddha",
            color = NbGold,
            fontSize = 30.sp,
            fontWeight = FontWeight.Bold,
        )
        Text(
            text = "Native Android shell",
            color = Color(0xFFD7D2C7),
            fontSize = 15.sp,
            modifier = Modifier.padding(top = 8.dp),
        )
    }
}
