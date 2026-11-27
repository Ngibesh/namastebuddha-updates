import hashlib
import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
APK = ROOT / "android" / "NamasteBuddha.apk"
SOURCE = ROOT / "mobile.html"
with zipfile.ZipFile(APK) as archive:
    asset = archive.read("assets/mobile.html")
source = SOURCE.read_bytes()
print("apk_asset_sha256", hashlib.sha256(asset).hexdigest())
print("source_sha256", hashlib.sha256(source).hexdigest())
print("asset_matches_source", asset == source)
print("apk_sha256", hashlib.sha256(APK.read_bytes()).hexdigest())
print("apk_bytes", APK.stat().st_size)
