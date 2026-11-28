import os

for key in sorted(os.environ):
    u = key.upper()
    if any(s in u for s in ("GITHUB", "CODEMAGIC", "APPLE", "APP_STORE", "FASTLANE", "CERTIFICATE", "PROVISION")):
        v = os.environ.get(key, "")
        print(key, "SET" if v else "UNSET", "len=" + str(len(v)) if v else "")
