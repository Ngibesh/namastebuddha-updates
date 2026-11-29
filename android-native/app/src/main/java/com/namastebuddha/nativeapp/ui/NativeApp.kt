package com.namastebuddha.nativeapp.ui

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Person
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.namastebuddha.nativeapp.api.ApiClient
import com.namastebuddha.nativeapp.models.ApiResult
import com.namastebuddha.nativeapp.models.DashboardData
import com.namastebuddha.nativeapp.models.Student
import com.namastebuddha.nativeapp.models.map
import com.namastebuddha.nativeapp.models.messageText
import com.namastebuddha.nativeapp.storage.OfflineStore
import com.namastebuddha.nativeapp.sync.Repository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

private sealed class Screen {
    object Login : Screen()
    object Dashboard : Screen()
    object Students : Screen()
    object Entry : Screen()
    object Income : Screen()
    object Pay : Screen()
    object Attendance : Screen()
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
                onEntry = { screen = Screen.Entry },
                onIncome = { screen = Screen.Income },
                onPay = { screen = Screen.Pay },
                onAttendance = { screen = Screen.Attendance },
                onSettings = { screen = Screen.Settings },
            )
            Screen.Students -> StudentsScreen(repo, onBack = { screen = Screen.Dashboard })
            Screen.Entry -> EntryScreen(repo, onBack = { screen = Screen.Dashboard })
            Screen.Income -> BillingScreen(
                repo,
                title = "Income",
                onBack = { screen = Screen.Dashboard },
            )
            Screen.Pay -> BillingScreen(
                repo,
                title = "Pay",
                onBack = { screen = Screen.Dashboard },
            )
            Screen.Attendance -> AttendanceScreen(repo, onBack = { screen = Screen.Dashboard })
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
            "Connection setup is automatic. No setup is required.",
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
    onEntry: () -> Unit,
    onIncome: () -> Unit,
    onPay: () -> Unit,
    onAttendance: () -> Unit,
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
                    onClick = onEntry,
                    icon = { Icon(Icons.Filled.Add, contentDescription = null) },
                    label = { Text("Entry") },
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
                Text("Offline — saved data is ready to use", color = Color(0xFFF2B632))
                Spacer(Modifier.height(8.dp))
            }
            when (val s = state) {
                null -> CircularProgressIndicator()
                is ApiResult.Error -> {
                    Text("Offline — you can still enter data", color = Color(0xFFF2B632))
                    Spacer(Modifier.height(6.dp))
                    Text(s.message, color = Color(0xFF9AA3AF))
                    Spacer(Modifier.height(12.dp))
                    Button(onClick = { scope.launch { state = repo.dashboard() } }) { Text("Refresh") }
                }
                is ApiResult.Success -> DashboardContent(s.data, onIncome, onPay, onAttendance)
                is ApiResult.Cached -> DashboardContent(s.data, onIncome, onPay, onAttendance)
                is ApiResult.Queued -> Text(s.message)
            }
        }
    }
}

@Composable
private fun DashboardContent(
    data: DashboardData,
    onIncome: () -> Unit,
    onPay: () -> Unit,
    onAttendance: () -> Unit,
) {
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = onIncome, modifier = Modifier.weight(1f)) { Text("Income") }
            Button(onClick = onPay, modifier = Modifier.weight(1f)) { Text("Pay") }
            Button(onClick = onAttendance, modifier = Modifier.weight(1f)) { Text("Attendance") }
        }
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

private data class NativeRecord(
    val id: String,
    val title: String,
    val subtitle: String,
    val trailing: String,
    val searchable: String,
)

private fun jsonText(json: JSONObject, key: String): String {
    val value = json.opt(key) ?: return ""
    if (value === JSONObject.NULL) return ""
    return value.toString()
}

private fun nativeRecord(json: JSONObject): NativeRecord {
    val id = jsonText(json, "id")
    val name = listOf("student_name", "name", "full_name")
        .map { jsonText(json, it) }
        .firstOrNull { it.isNotBlank() }
        .orEmpty()
    val identity = listOf("admission_no", "student_phone", "phone", "invoice_no", "custom_bill_no")
        .map { jsonText(json, it) }
        .filter { it.isNotBlank() }
        .joinToString("  ")
    val facts = listOf("date", "package_name", "method", "status", "check_in", "check_out", "amount", "total", "paid", "due")
        .map { jsonText(json, it) }
        .filter { it.isNotBlank() }
        .joinToString("  ")
    val searchable = buildString {
        val keys = json.keys()
        while (keys.hasNext()) {
            val key = keys.next()
            if (key.equals("notes", true) || key.equals("description", true)) continue
            val value = jsonText(json, key)
            if (value.isNotBlank()) append(value).append(' ')
        }
    }
    val total = jsonText(json, "total").ifBlank { jsonText(json, "amount") }
    val due = jsonText(json, "due")
    val trailing = listOf(
        total.takeIf { it.isNotBlank() }?.let { "Total: $it" }.orEmpty(),
        due.takeIf { it.isNotBlank() && it !in setOf("0", "0.0") }?.let { "Due: $it" }.orEmpty(),
    ).filter { it.isNotBlank() }.joinToString("  ")
    return NativeRecord(
        id = id,
        title = name.ifBlank { "Record #$id" },
        subtitle = listOf(identity, facts).filter { it.isNotBlank() }.joinToString("\n"),
        trailing = trailing,
        searchable = searchable,
    )
}

private fun Student.asNativeRecord(): NativeRecord = NativeRecord(
    id = id.toString(),
    title = name,
    subtitle = listOf("Admission: $admissionNo", "Phone: $phone").joinToString("\n"),
    trailing = "Due: ${money(dueAmount)}",
    searchable = listOf(name, admissionNo, phone, status).joinToString(" "),
)

/** Read-only history access that reuses the signed-in API client and its offline cache. */
private class RecordReader(context: Context, private val repo: Repository) {
    private val api = ApiClient(
        sessionProvider = { repo.session() },
        offline = OfflineStore(context.applicationContext),
    )

    suspend fun billingHistory(): ApiResult<List<NativeRecord>> = withContext(Dispatchers.IO) {
        // Billing rows carry student names/admission numbers but not phones; add the
        // existing student directory lookup so phone searches work here too.
        val phones = HashMap<String, String>()
        when (val result = repo.students()) {
            is ApiResult.Success -> result.data.forEach { phones[it.id.toString()] = it.phone }
            is ApiResult.Cached -> result.data.forEach { phones[it.id.toString()] = it.phone }
            else -> Unit
        }
        rows("/api/billing?limit=200", "billing", phones)
    }

    suspend fun attendanceHistory(): ApiResult<List<NativeRecord>> =
        rows("/api/records?table=attendance&limit=200", "records")

    suspend fun admissionRows(): ApiResult<List<NativeRecord>> = withContext(Dispatchers.IO) {
        repo.students().map { students -> students.map { it.asNativeRecord() } }
    }

    private suspend fun rows(
        path: String,
        arrayKey: String,
        phones: Map<String, String> = emptyMap(),
    ): ApiResult<List<NativeRecord>> = withContext(Dispatchers.IO) {
        api.get(path).map { raw ->
            val array = JSONObject(raw).optJSONArray(arrayKey) ?: return@map emptyList()
            (0 until array.length()).map { index ->
                val json = array.getJSONObject(index)
                val record = nativeRecord(json)
                val phone = phones[jsonText(json, "student_id")].orEmpty()
                if (phone.isBlank()) record else record.copy(searchable = "${record.searchable} $phone")
            }
        }
    }
}

@Composable
private fun rememberRecordReader(repo: Repository): RecordReader {
    val context = LocalContext.current
    return remember(repo) { RecordReader(context, repo) }
}

private fun ApiResult<List<NativeRecord>>?.rowsOrEmpty(): List<NativeRecord> = when (this) {
    is ApiResult.Success -> data
    is ApiResult.Cached -> data
    else -> emptyList()
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SearchField(query: String, onQueryChange: (String) -> Unit, label: String) {
    OutlinedTextField(
        value = query,
        onValueChange = onQueryChange,
        label = { Text(label) },
        singleLine = true,
        trailingIcon = {
            if (query.isNotEmpty()) {
                IconButton(onClick = { onQueryChange("") }) {
                    Icon(Icons.Filled.Close, contentDescription = "Clear search")
                }
            }
        },
        modifier = Modifier.fillMaxWidth(),
    )
}

@Composable
private fun RecordList(rows: List<NativeRecord>, modifier: Modifier = Modifier) {
    LazyColumn(modifier = modifier, contentPadding = PaddingValues(4.dp)) {
        items(rows) { row ->
            Card(Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
                Column(Modifier.padding(12.dp)) {
                    Text(row.title, style = MaterialTheme.typography.titleMedium)
                    if (row.subtitle.isNotBlank()) {
                        Text(row.subtitle, style = MaterialTheme.typography.bodySmall, color = Color(0xFF9AA3AF))
                    }
                    if (row.trailing.isNotBlank()) {
                        Text(row.trailing, style = MaterialTheme.typography.bodyMedium, color = Color(0xFFF2B632))
                    }
                }
            }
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
        it.name.contains(query, true) || it.admissionNo.contains(query, true) ||
            it.phone.contains(query, true) || it.status.contains(query, true)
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
                Text("Offline — saved students are ready", color = Color(0xFFF2B632))
            }
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                label = { Text("Search by name, admission no or phone") },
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
                                Text("Phone: ${student.phone}")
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

private data class BillingDraft(
    val packageName: String = "",
    val amount: String = "0",
    val paid: String = "0",
    val discount: String = "0",
    val tax: String = "0",
    val method: String = "Cash",
    val customBillNo: String = "",
    val issuedBy: String = "",
)

private fun draftTotal(draft: BillingDraft): Double {
    val amount = maxOf(0.0, draft.amount.toDoubleOrNull() ?: 0.0)
    val tax = maxOf(0.0, draft.tax.toDoubleOrNull() ?: 0.0)
    val discount = maxOf(0.0, draft.discount.toDoubleOrNull() ?: 0.0)
    return maxOf(0.0, amount + tax - discount)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun BillingFields(
    draft: BillingDraft,
    onChange: (BillingDraft) -> Unit,
    includeTax: Boolean = true,
    includeMethod: Boolean = true,
    includeBillNo: Boolean = true,
) {
    var packageExpanded by remember { mutableStateOf(false) }
    var methodExpanded by remember { mutableStateOf(false) }
    val packages = listOf("Basic", "Standard", "Premium", "Professional")
    val methods = listOf("Cash", "Bank", "UPI", "Card")

    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Box {
            OutlinedTextField(
                value = draft.packageName,
                onValueChange = { onChange(draft.copy(packageName = it)) },
                label = { Text("Package") },
                singleLine = true,
                trailingIcon = {
                    IconButton(onClick = { packageExpanded = true }) {
                        Icon(Icons.Filled.Add, contentDescription = "Choose package")
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            )
            DropdownMenu(
                expanded = packageExpanded,
                onDismissRequest = { packageExpanded = false },
            ) {
                packages.forEach { option ->
                    DropdownMenuItem(
                        text = { Text(option) },
                        onClick = {
                            onChange(draft.copy(packageName = option))
                            packageExpanded = false
                        },
                    )
                }
            }
        }
        OutlinedTextField(
            value = draft.amount,
            onValueChange = { onChange(draft.copy(amount = it)) },
            label = { Text("Package invoice amount (Rs)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = draft.paid,
            onValueChange = { onChange(draft.copy(paid = it)) },
            label = { Text("Advanced / paid now (Rs)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = draft.discount,
            onValueChange = { onChange(draft.copy(discount = it)) },
            label = { Text("Discount amount (Rs)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        if (includeTax) {
            OutlinedTextField(
                value = draft.tax,
                onValueChange = { onChange(draft.copy(tax = it)) },
                label = { Text("Additional tax (Rs)") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (includeMethod) {
            Box {
                OutlinedTextField(
                    value = draft.method,
                    onValueChange = { onChange(draft.copy(method = it)) },
                    label = { Text("Method") },
                    singleLine = true,
                    trailingIcon = {
                        IconButton(onClick = { methodExpanded = true }) {
                            Icon(Icons.Filled.Add, contentDescription = "Choose method")
                        }
                    },
                    modifier = Modifier.fillMaxWidth(),
                )
                DropdownMenu(
                    expanded = methodExpanded,
                    onDismissRequest = { methodExpanded = false },
                ) {
                    methods.forEach { option ->
                        DropdownMenuItem(
                            text = { Text(option) },
                            onClick = {
                                onChange(draft.copy(method = option))
                                methodExpanded = false
                            },
                        )
                    }
                }
            }
        }
        if (includeBillNo) {
            OutlinedTextField(
                value = draft.customBillNo,
                onValueChange = { onChange(draft.copy(customBillNo = it)) },
                label = { Text("Custom bill number") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
        }
        OutlinedTextField(
            value = draft.issuedBy,
            onValueChange = { onChange(draft.copy(issuedBy = it)) },
            label = { Text("Issued by") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        Text(
            "Total Rs. %.2f".format(draftTotal(draft)),
            style = MaterialTheme.typography.titleMedium,
            color = Color(0xFFF2B632),
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun EntryScreen(repo: Repository, onBack: () -> Unit) {
    var name by remember { mutableStateOf("") }
    var admissionNo by remember { mutableStateOf("") }
    var customBillNo by remember { mutableStateOf("") }
    var phone by remember { mutableStateOf("") }
    var draft by remember { mutableStateOf(BillingDraft(issuedBy = repo.issuedByLabel())) }
    var message by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var admissionQuery by remember { mutableStateOf("") }
    var admissionRows by remember { mutableStateOf<ApiResult<List<NativeRecord>>?>(null) }
    val scope = rememberCoroutineScope()
    val reader = rememberRecordReader(repo)
    LaunchedEffect(Unit) { admissionRows = reader.admissionRows() }
    val matchingAdmissions = admissionRows.rowsOrEmpty().filter {
        it.searchable.contains(admissionQuery.trim(), true)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("New student") },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
            )
        },
    ) { padding ->
        Column(
            Modifier.fillMaxSize().padding(padding).padding(16.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            OutlinedTextField(
                value = admissionNo,
                onValueChange = { admissionNo = it },
                label = { Text("Admission no") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = customBillNo,
                onValueChange = { customBillNo = it },
                label = { Text("Custom bill number") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = name,
                onValueChange = { name = it },
                label = { Text("Name") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = phone,
                onValueChange = { phone = it },
                label = { Text("Phone") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            BillingFields(
                draft = draft,
                onChange = { draft = it },
                includeTax = false,
                includeMethod = false,
                includeBillNo = false,
            )
            Button(
                onClick = {
                    if (name.isBlank() || admissionNo.isBlank() || customBillNo.isBlank() || phone.isBlank()) {
                        message = "Enter admission no, custom bill number, name and phone"
                        return@Button
                    }
                    busy = true
                    message = ""
                    scope.launch {
                        val result = repo.addStudentOffline(
                            name = name,
                            admissionNo = admissionNo,
                            customBillNo = customBillNo,
                            phone = phone,
                            packageName = draft.packageName,
                            amount = draft.amount,
                            discount = draft.discount,
                        )
                        busy = false
                        message = when (result) {
                            is ApiResult.Success, is ApiResult.Queued -> "Saved on this device; it will send automatically"
                            else -> result.messageText()
                        }
                        if (result is ApiResult.Success || result is ApiResult.Queued) {
                            name = ""
                            admissionNo = ""
                            customBillNo = ""
                            phone = ""
                            draft = BillingDraft(issuedBy = repo.issuedByLabel())
                            admissionRows = reader.admissionRows()
                        }
                    }
                },
                enabled = !busy,
                modifier = Modifier.fillMaxWidth(),
            ) { Text(if (busy) "Saving..." else "Save") }
            if (message.isNotBlank()) Text(message, color = Color(0xFFF2B632))
            Text(
                "Works offline. Saved entries send automatically when connected.",
                style = MaterialTheme.typography.bodySmall,
                color = Color(0xFF9AA3AF),
            )
            Text("Admission records", style = MaterialTheme.typography.titleMedium)
            SearchField(
                query = admissionQuery,
                onQueryChange = { admissionQuery = it },
                label = "Search name, admission no or phone",
            )
            if (admissionRows is ApiResult.Cached<*>) {
                Text("Offline — saved admissions are ready", color = Color(0xFFF2B632))
            }
            if (admissionRows is ApiResult.Error) {
                Text(
                    (admissionRows as ApiResult.Error).message,
                    style = MaterialTheme.typography.bodySmall,
                    color = Color(0xFF9AA3AF),
                )
            }
            RecordList(matchingAdmissions, Modifier.fillMaxWidth().heightIn(max = 220.dp))
            if (admissionQuery.isNotBlank() && matchingAdmissions.isEmpty()) {
                Text("No matching admissions", style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun BillingScreen(repo: Repository, title: String, onBack: () -> Unit) {
    var studentId by remember { mutableStateOf("") }
    var draft by remember { mutableStateOf(BillingDraft(issuedBy = repo.issuedByLabel())) }
    var message by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var historyQuery by remember { mutableStateOf("") }
    var historyRows by remember { mutableStateOf<ApiResult<List<NativeRecord>>?>(null) }
    val scope = rememberCoroutineScope()
    val reader = rememberRecordReader(repo)
    LaunchedEffect(Unit) { historyRows = reader.billingHistory() }
    val matchingBills = historyRows.rowsOrEmpty().filter {
        it.searchable.contains(historyQuery.trim(), true)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(title) },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
            )
        },
    ) { padding ->
        Column(
            Modifier.fillMaxSize().padding(padding).padding(16.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            OutlinedTextField(
                value = studentId,
                onValueChange = { studentId = it },
                label = { Text("Student ID") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            BillingFields(draft = draft, onChange = { draft = it })
            Button(
                onClick = {
                    if (studentId.isBlank()) {
                        message = "Enter a student ID"
                        return@Button
                    }
                    busy = true
                    message = ""
                    scope.launch {
                        val result = repo.addIncome(
                            studentId = studentId,
                            packageName = draft.packageName,
                            amount = draft.amount,
                            paid = draft.paid,
                            discount = draft.discount,
                            tax = draft.tax,
                            method = draft.method,
                            customBillNo = draft.customBillNo,
                        )
                        busy = false
                        message = when (result) {
                            is ApiResult.Success, is ApiResult.Queued -> "Saved on this device; it will send automatically"
                            else -> result.messageText()
                        }
                        if (result is ApiResult.Success || result is ApiResult.Queued) {
                            studentId = ""
                            draft = BillingDraft(issuedBy = repo.issuedByLabel())
                            historyRows = reader.billingHistory()
                        }
                    }
                },
                enabled = !busy,
                modifier = Modifier.fillMaxWidth(),
            ) { Text(if (busy) "Saving..." else "Save") }
            if (message.isNotBlank()) Text(message, color = Color(0xFFF2B632))
            Text(
                "Works offline. Saved entries send automatically when connected.",
                style = MaterialTheme.typography.bodySmall,
                color = Color(0xFF9AA3AF),
            )
            Text("Billing history", style = MaterialTheme.typography.titleMedium)
            SearchField(
                query = historyQuery,
                onQueryChange = { historyQuery = it },
                label = "Search by name, admission no, phone, date, bill no or package",
            )
            if (historyRows is ApiResult.Cached<*>) {
                Text("Offline — saved billing history is ready", color = Color(0xFFF2B632))
            }
            if (historyRows is ApiResult.Error) {
                Text(
                    (historyRows as ApiResult.Error).message,
                    style = MaterialTheme.typography.bodySmall,
                    color = Color(0xFF9AA3AF),
                )
            }
            RecordList(matchingBills, Modifier.fillMaxWidth().heightIn(max = 240.dp))
            if (historyQuery.isNotBlank() && matchingBills.isEmpty()) {
                Text("No matching bills", style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@Composable
private fun TimeBox(label: String, value: String, onChange: (String) -> Unit) {
    val context = LocalContext.current
    OutlinedTextField(
        value = value,
        onValueChange = {},
        label = { Text(label) },
        readOnly = true,
        singleLine = true,
        trailingIcon = {
            IconButton(
                onClick = {
                    val parts = value.split(":")
                    val hour = parts.getOrNull(0)?.toIntOrNull() ?: 9
                    val minute = parts.getOrNull(1)?.toIntOrNull() ?: 0
                    TimePickerDialog(
                        context,
                        { _, h, m -> onChange("%02d:%02d".format(h, m)) },
                        hour,
                        minute,
                        true,
                    ).show()
                },
            ) { Icon(Icons.Filled.Add, contentDescription = "Choose time") }
        },
        modifier = Modifier.fillMaxWidth(),
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AttendanceScreen(repo: Repository, onBack: () -> Unit) {
    val context = LocalContext.current
    var studentId by remember { mutableStateOf("") }
    var date by remember { mutableStateOf("") }
    var status by remember { mutableStateOf("Present") }
    var checkIn by remember { mutableStateOf("") }
    var checkOut by remember { mutableStateOf("") }
    var message by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var attendanceQuery by remember { mutableStateOf("") }
    var attendanceRows by remember { mutableStateOf<ApiResult<List<NativeRecord>>?>(null) }
    val scope = rememberCoroutineScope()
    val reader = rememberRecordReader(repo)
    LaunchedEffect(Unit) { attendanceRows = reader.attendanceHistory() }
    val matchingAttendance = attendanceRows.rowsOrEmpty().filter {
        it.searchable.contains(attendanceQuery.trim(), true)
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Attendance") },
                navigationIcon = { TextButton(onClick = onBack) { Text("Back") } },
            )
        },
    ) { padding ->
        Column(
            Modifier.fillMaxSize().padding(padding).padding(16.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            OutlinedTextField(
                value = studentId,
                onValueChange = { studentId = it },
                label = { Text("Student ID") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = date,
                onValueChange = { date = it },
                label = { Text("Date (YYYY-MM-DD)") },
                readOnly = true,
                singleLine = true,
                trailingIcon = {
                    IconButton(
                        onClick = {
                            val parts = date.split("-")
                            val year = parts.getOrNull(0)?.toIntOrNull() ?: 2026
                            val month = (parts.getOrNull(1)?.toIntOrNull() ?: 1) - 1
                            val day = parts.getOrNull(2)?.toIntOrNull() ?: 1
                            DatePickerDialog(
                                context,
                                { _, y, m, d -> date = "%04d-%02d-%02d".format(y, m + 1, d) },
                                year,
                                month,
                                day,
                            ).show()
                        },
                    ) { Icon(Icons.Filled.Add, contentDescription = "Choose date") }
                },
                modifier = Modifier.fillMaxWidth(),
            )
            OutlinedTextField(
                value = status,
                onValueChange = { status = it },
                label = { Text("Status") },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
            TimeBox("Check in", checkIn) { checkIn = it }
            TimeBox("Check out", checkOut) { checkOut = it }
            Text("Issued by: ${repo.issuedByLabel()}", style = MaterialTheme.typography.bodySmall)
            Button(
                onClick = {
                    if (studentId.isBlank() || date.isBlank()) {
                        message = "Enter a student ID and choose a date"
                        return@Button
                    }
                    busy = true
                    message = ""
                    scope.launch {
                        val result = repo.markAttendance(studentId, date, status, checkIn, checkOut)
                        busy = false
                        message = when (result) {
                            is ApiResult.Success, is ApiResult.Queued -> "Saved on this device; it will send automatically"
                            else -> result.messageText()
                        }
                        if (result is ApiResult.Success || result is ApiResult.Queued) {
                            attendanceRows = reader.attendanceHistory()
                        }
                    }
                },
                enabled = !busy,
                modifier = Modifier.fillMaxWidth(),
            ) { Text(if (busy) "Saving..." else "Save") }
            if (message.isNotBlank()) Text(message, color = Color(0xFFF2B632))
            Text(
                "Works offline. Saved entries send automatically when connected.",
                style = MaterialTheme.typography.bodySmall,
                color = Color(0xFF9AA3AF),
            )
            Text("Attendance history", style = MaterialTheme.typography.titleMedium)
            SearchField(
                query = attendanceQuery,
                onQueryChange = { attendanceQuery = it },
                label = "Search by student, admission no, phone or date",
            )
            if (attendanceRows is ApiResult.Cached<*>) {
                Text("Offline — saved attendance is ready", color = Color(0xFFF2B632))
            }
            if (attendanceRows is ApiResult.Error) {
                Text(
                    (attendanceRows as ApiResult.Error).message,
                    style = MaterialTheme.typography.bodySmall,
                    color = Color(0xFF9AA3AF),
                )
            }
            RecordList(matchingAttendance, Modifier.fillMaxWidth().heightIn(max = 240.dp))
            if (attendanceQuery.isNotBlank() && matchingAttendance.isEmpty()) {
                Text("No matching attendance records", style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(repo: Repository, onBack: () -> Unit, onLogout: () -> Unit) {
    val context = LocalContext.current
    var queued by remember { mutableStateOf(repo.pendingCount()) }
    var message by remember { mutableStateOf("") }
    var updateUrl by remember { mutableStateOf<String?>(null) }
    var updateInfo by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) {
        when (val result = repo.checkUpdate()) {
            is ApiResult.Success -> {
                updateUrl = result.data
                updateInfo = "Update ready"
            }
            else -> updateInfo = result.messageText()
        }
    }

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
            if (updateInfo.isNotBlank()) {
                Spacer(Modifier.height(6.dp))
                Text(updateInfo, style = MaterialTheme.typography.bodySmall, color = Color(0xFF9AA3AF))
            }
            if (updateUrl != null) {
                Spacer(Modifier.height(6.dp))
                Button(
                    onClick = { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(updateUrl))) },
                    modifier = Modifier.fillMaxWidth(),
                ) { Text("Install update") }
            }
            Spacer(Modifier.height(16.dp))
            Text("Pending offline changes: $queued")
            Spacer(Modifier.height(10.dp))
            Button(
                onClick = {
                    scope.launch {
                        val sent = repo.syncNow()
                        queued = repo.pendingCount()
                        message = if (sent > 0) "Sent $sent saved change(s)" else "No changes waiting"
                    }
                },
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Send saved changes") }
            Spacer(Modifier.height(10.dp))
            TextButton(onClick = onLogout, modifier = Modifier.fillMaxWidth()) { Text("Sign out") }
            if (message.isNotBlank()) {
                Spacer(Modifier.height(12.dp))
                Text(message, color = Color(0xFFF2B632))
            }
            Spacer(Modifier.height(24.dp))
            Text(
                "Connection setup is automatic and stays hidden.",
                style = MaterialTheme.typography.bodySmall,
                color = Color(0xFF9AA3AF),
            )
        }
    }
}

private fun money(value: Double): String = String.format("%,.2f", value)
