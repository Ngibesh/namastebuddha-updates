import os
import sqlite3

local_appdata = os.environ.get('LOCALAPPDATA', os.path.join(os.path.expanduser('~'), 'AppData', 'Local'))
paths = [
    os.path.join(local_appdata, 'Google', 'Chrome', 'User Data', 'Default', 'Network', 'Cookies'),
    os.path.join(local_appdata, 'Temp', 'opencode', 'cf-puppeteer-profile', 'Default', 'Network', 'Cookies'),
]
query = ("select host_key,name from cookies where host_key like '%cloudflare%' "
         "or host_key like '%google.com%' order by host_key,name limit 80")
for path in paths:
    print('DB=', path)
    try:
        con = sqlite3.connect('file:' + path + '?mode=ro', uri=True, timeout=5)
        print('TOTAL_COOKIES=', con.execute('select count(*) from cookies').fetchone()[0])
        for row in con.execute(query):
            print(' ', row[0], row[1])
        con.close()
    except Exception as exc:
        print('ERR=', exc)
