package com.namastebuddha.nativeapp.ui

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.namastebuddha.nativeapp.models.ApiResult
import com.namastebuddha.nativeapp.models.DashboardData
import com.namastebuddha.nativeapp.models.Student
import com.namastebuddha.nativeapp.models.messageText
import com.namastebuddha.nativeapp.sync.Repository
import kotlinx.coroutines.launch

private sealed class Screen {
    object Login : Screen()
    object Dashboard : Screen()
    object Students : Screen()
    object Settings : Screen()
}

@Composable
fun NbTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            primary = Color(0xFFF2B632),
            onPrimary = Color(0xFF111418),
            surface = Color(0xFF0E1116),
            onSurface = Color(0xFFF4F6F8),
            surfaceVariant = Color(0xFF171C24),
            error = Color(0xFFFF6B6B),
        ),
        content = content,
    )
}

@Composable
fun NativeAppRoot(context: Context) {
    val repo = remember { Repository(context) }
    var screen by remember {
        mutableStateOf<Screen>(if (repo.session() != null) Screen.Dashboard else Screen.Login)
    }
    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
        when (screen) {
            Screen.Login -> LoginScreen(repo, onSuccess = { screen = Screen.Dashboard })
            Screen.Dashboard -> DashboardScreen(
                repo,
                onStudents = { screen = Screen.Students },
                onSettings = { screen = Screen.Settings },
            )
            Screen.Students -> StudentsScreen(repo, onBack = { screen = Screen.Dashboard })
            Screen.Settings -> SettingsScreen(
                repo,
                onBack = { screen = Screen.Dashboard },
                onLogout = { repo.logout(); screen = Screen.Login },
            )
        }
    }
}

@Composable
fun LoginScreen(repo: Repository, onSuccess: () -> Unit) {
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var error by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val savedSession = remember { repo.session() != null }

    Column(
        modifier = Modifier.fillMaxSize().padding(24.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Text("Namaste Buddha ERP", style = MaterialTheme.typography.headlineMedium, color = Color(0xFFF2B632))
        Spacer(Modifier.height(8.dp))
        Text("Sign in to continue", style = MaterialTheme.typography.bodyMedium)
        Spacer(Modifier.height(24.dp))
        OutlinedTextField(
            value = username,
            onValueChange = { username = it },
            label = { Text("Username") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(12.dp))
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            label = { Text("Password") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            modifier = Modifier.fillMaxWidth(),
        )
        Spacer(Modifier.height(20.dp))
        Button(
            onClick = {
                if (username.isBlank() || password.isBlank()) {
                    error = "Enter your username and password"
                    return@Button
                }
                busy = true
                error = ""
                scope.launch {
                    val result = repo.login(username.trim(), password)
                    busy = false
                    if (result is ApiResult.Success) onSuccess() else error = result.messageText()
                }
            },
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text(if (busy) "Signing in..." else "Sign in")
        }
        if (savedSession) {
            TextButton(onClick = onSuccess, modifier = Modifier.fillMaxWidth()) {
                Text("Continue with saved session")
            }
        }
        if (error.isNotBlank()) {
            Spacer(Modifier.height(12.dp))
            Text(error, color = MaterialTheme.colorScheme.error)
        }
        Spacer(Modifier.height(32.dp))
        Text(
            "Your server is discovered automatically. No setup is required.",
            style = MaterialTheme.typography.bodySmall,
            color = Color(0xFF9AA3AF),
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DashboardScreen(
    repo: Repository,
    onStudents: () -> Unit,
    onSettings: () -> Unit,
) {
    var state by remember { mutableStateOf<ApiResult<DashboardData>?>(null) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) { state = repo.dashboard() }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Namaste Buddha ERP") },
                actions = {
                    IconButton(onClick = { scope.launch { state = repo.dashboard() } }) {
                        Icon(Icons.Filled.Refresh, contentDescription = "Refresh")
                    }
                },
            )
        },
        bottomBar = {
            NavigationBar {
                NavigationBarItem(
                    selected = true,
                    onClick = {},
                    icon = {},
                    label = { Text("Dashboard") },
                )
                NavigationBarItem(
                    selected = false,
                    onClick = onStudents,
                    icon = { Icon(Icons.Filled.Person, contentDescription = null) },
                    label = { Text("Students") },
                )
                NavigationBarItem(
                    selected = false,
                    onClick = onSettings,
                    icon = { Icon(Icons.Filled.Settings, contentDescription = null) },
                    label = { Text("Settings") },
                )
            }
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).padding(16.dp)) {
            if (state is ApiResult.Cached<*>) {
                Text("Offline — showing saved data", color = Color(0xFFF2B632))
                Spacer(Modifier.height(8.dp))
            }
            when (val s = state) {
                null -> CircularProgressIndicator()
                is ApiResult.Error -> {
                    Text(s.message, color = MaterialTheme.colorScheme.error)
                    Spacer(Modifier.height(12.dp))
                    Button(onClick = { scope.launch { state = repo.dashboard() } }) { Text("Retry") }
                }
                is ApiResult.Success -> DashboardContent(s.data)
                is ApiResult.Cached -> DashboardContent(s.data)
                is ApiResult.Queued -> Text(s.message)
            }
        }
    }
}

@Composable
private fun DashboardContent(data: DashboardData) {
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            KpiCard("Today revenue", money(data.todayRevenue), Modifier.weight(1f))
            KpiCard("Month revenue", money(data.monthRevenue), Modifier.weight(1f))
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            KpiCard("Active students", data.activeStudents.toString(), Modifier.weight(1f))
            KpiCard("Outstanding", money(data.outstandingFees), Modifier.weight(1f))
        }
        KpiCard("Pending sync", data.pendingSync.toString(), Modifier.fillMaxWidth())
    }
}

@Composable
private fun KpiCard(label: String, value: String, modifier: Modifier = Modifier) {
    Card(modifier = modifier) {
        Column(Modifier.padding(14.dp)) {
            Text(label, style = MaterialTheme.typography.labelMedium, color = Color(0xFF9AA3AF))
            Text(value, style = MaterialTheme.typography.titleLarge, color = Color(0xFFF2B632))
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun StudentsScreen(repo: Repository, onBack: () -> Unit) {
    var query by remember { mutableStateOf("") }
    var state by remember { mutableStateOf<ApiResult<List<Student>>?>(null) }
    LaunchedEffect(Unit) { state = repo.students() }
    val students = when (val s = state) {
        is ApiResult.Success -> s.data
        is ApiResult.Cached -> s.data
        else -> emptyList()
    }
    val filtered = students.filter {
        it.name.contains(query, true) || it.admissionNo.contains(query, true)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Students") },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
            )
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).padding(12.dp)) {
            if (state is ApiResult.Cached<*>) {
                Text("Offline — showing saved students", color = Color(0xFFF2B632))
            }
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                label = { Text("Search by name or admission no") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(10.dp))
            when (val s = state) {
                null -> CircularProgressIndicator()
                is ApiResult.Error -> Text(s.message, color = MaterialTheme.colorScheme.error)
                is ApiResult.Success, is ApiResult.Cached -> LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(4.dp),
                ) {
                    items(filtered) { student ->
                        Card(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                            Column(Modifier.padding(12.dp)) {
                                Text(student.name, style = MaterialTheme.typography.titleMedium)
                                Text("Admission: ${student.admissionNo}")
                                Text("Due: ${money(student.dueAmount)}")
                            }
                        }
                    }
                }
                is ApiResult.Queued -> Text(s.message)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(repo: Repository, onBack: () -> Unit, onLogout: () -> Unit) {
    var queued by remember { mutableStateOf(repo.pendingCount()) }
    var message by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Settings") },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
            )
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).padding(16.dp)) {
            Text("Namaste Buddha ERP", style = MaterialTheme.typography.titleLarge)
            Text("Version 13.39 (build 52) — native")
            Spacer(Modifier.height(16.dp))
            Text("Pending offline changes: $queued")
            Spacer(Modifier.height(10.dp))
            Button(
                onClick = {
                    scope.launch {
                        val sent = repo.syncNow()
                        queued = repo.pendingCount()
                        message = if (sent > 0) "Replayed $sent change(s)" else "Nothing to replay"
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Sync now") }
            Spacer(Modifier.height(10.dp))
            TextButton(onClick = onLogout, modifier = Modifier.fillMaxWidth()) { Text("Sign out") }
            if (message.isNotBlank()) {
                Spacer(Modifier.height(12.dp))
                Text(message, color = Color(0xFFF2B632))
            }
            Spacer(Modifier.height(24.dp))
            Text(
                "The ERP server is discovered automatically and is never shown in the app.",
                style = MaterialTheme.typography.bodySmall,
                color = Color(0xFF9AA3AF),
            )
        }
    }
}

private fun money(value: Double): String = String.format("%,.2f", value)
