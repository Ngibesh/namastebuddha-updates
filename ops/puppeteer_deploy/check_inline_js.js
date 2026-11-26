// Syntax-check every inline <script> block in mobile.html without executing it.
const fs = require('fs');
const html = fs.readFileSync('D:/NamasteBuddhaERP/mobile.html', 'utf8');
const re = /<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/gi;
let match, count = 0, failed = 0;
while ((match = re.exec(html))) {
  const code = match[1].trim();
  if (!code) continue;
  count++;
  try {
    new Function(code);
    console.log('PASS inline script #' + count + ' bytes=' + code.length);
  } catch (e) {
    failed++;
    console.log('FAIL inline script #' + count + ': ' + e.message);
  }
}
console.log('TOTAL ' + count + ' FAILURES ' + failed);
process.exit(failed ? 1 : 0);
