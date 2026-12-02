"""Apply Esgram UI to the pinned Telegram Android checkout before building."""
from pathlib import Path
import os
import subprocess
import re
import sys

root = Path(sys.argv[1])
revision = "21f7d109da6ab3506c9e9577f98c6a38771ab335"
if subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip() != revision:
    raise SystemExit("Use Telegram Android revision " + revision)
src = root / "TMessagesProj/src/main"
ui = src / "java/org/telegram/ui"

# Keep credentials out of the tracked Android sources. Gradle generates BuildConfig.
build_vars = src / "java/org/telegram/messenger/BuildVars.java"
definitions = build_vars.read_text(encoding="utf8")
owner_id = os.getenv("ESGRAM_OWNER_ID", "0").strip() or "0"
if not re.fullmatch(r"0|[1-9][0-9]{0,18}", owner_id) or int(owner_id) > 2**63 - 1:
    raise SystemExit("Invalid ESGRAM_OWNER_ID")
owner_field = "    public static final long ESGRAM_OWNER_ID = " + owner_id + "L;"
if "public static final long ESGRAM_OWNER_ID" in definitions:
    definitions = re.sub(r"    public static final long ESGRAM_OWNER_ID = \d+L;", owner_field, definitions)
else:
    definitions = definitions.replace("public class BuildVars {", "public class BuildVars {\n" + owner_field)
for field, java_type in [("APP_ID", "int"), ("APP_HASH", "String")]:
    pattern = rf"(public static {java_type} {field} = )[^;]+;"
    definitions, count = re.subn(pattern, rf"\g<1>BuildConfig.ESGRAM_{field};", definitions)
    if count != 1:
        raise SystemExit("Unexpected Telegram credential declaration: " + field)
module_build = root / "TMessagesProj/build.gradle"
gradle_text = module_build.read_text(encoding="utf8")
settings = Path(__file__).with_name("credentials.gradle").read_text(encoding="utf8")
if settings not in gradle_text:
    module_build.write_text(gradle_text.rstrip() + "\n\n" + settings, encoding="utf8")
build_vars.write_text(definitions, encoding="utf8")

# The upstream Firebase registration belongs to Telegram. Enable the plugin
# when the standalone APK has a Firebase client registered for its own package.
standalone = root / "TMessagesProj_AppStandalone/build.gradle"
plugin = "apply plugin: 'com.google.gms.google-services'"
guard = """def firebaseConfig = file('google-services.json')
if (firebaseConfig.exists() && new groovy.json.JsonSlurper().parse(firebaseConfig).client.any {
    it.client_info.android_client_info?.package_name == APP_PACKAGE + '.web'
}) {
    apply plugin: 'com.google.gms.google-services'
}"""
standalone_text = standalone.read_text(encoding="utf8")
if guard not in standalone_text:
    standalone_text = standalone_text.replace(plugin, guard)
# Use the developer's local Android debug key for test installs.
standalone_text = re.sub(r"(signingConfigs\s*\{)\s*debug\s*\{[^{}]*\}", r"\1", standalone_text, count=1)
standalone.write_text(standalone_text, encoding="utf8")

def insert(file, code):
    text = file.read_text(encoding="utf8")
    marker = "ActionBarMenu menu = actionBar.createMenu();"
    if text.count(marker) != 1:
        raise SystemExit("Unexpected menu layout in " + str(file))
    if code not in text:
        file.write_text(text.replace(marker, marker + "\n" + code), encoding="utf8")

insert(ui / "ChatActivity.java", '''        if (dialog_id > 0 && currentEncryptedChat == null) {
            menu.addItem(9901, R.drawable.esgram_mark).setOnClickListener(v -> {
                android.app.AlertDialog.Builder actions = new android.app.AlertDialog.Builder(getParentActivity());
                actions.setTitle("Esgram · Этот чат");
                actions.setItems(new String[]{"Действия с собеседником ▸", "Стиль текста ▸"}, (d, group) -> {
                    String[] labels = group == 0 ? new String[]{"Заглушить", "Снять мут", "Переключить клон"}
                            : new String[]{"Обычный", "Пират", "Шёпот", "Капс"};
                    String[] commands = group == 0 ? new String[]{".мут", ".размут", ".клон"}
                            : new String[]{".обычный", ".пират", ".шепот", ".капс"};
                    new android.app.AlertDialog.Builder(getParentActivity()).setItems(labels, (sub, i) -> {
                        if (chatActivityEnterView != null) chatActivityEnterView.setFieldText(commands[i]);
                    }).show();
                }).show();
            });
        }''')
insert(ui / "DialogsActivity.java", '''        if (!onlySelect && folderId == 0) {
            View esgramButton = menu.addItem(9901, R.drawable.esgram_mark);
            esgramButton.setContentDescription("Настройки Esgram");
            Runnable openBot = () -> org.telegram.messenger.browser.Browser.openUrl(getParentActivity(), "https://t.me/esgrambot");
            esgramButton.setOnClickListener(v -> new android.app.AlertDialog.Builder(getParentActivity())
                    .setTitle("Настройки Esgram").setItems(new String[]{"Удалённые чаты", "Настройки прокси", "Открыть @esgrambot"}, (d, i) -> {
                        if (i == 0) getParentActivity().startActivity(new android.content.Intent(getParentActivity(), esgram.local.ArchiveActivity.class));
                        else if (i == 1) presentFragment(new ProxyListActivity());
                        else openBot.run();
                    }).show());
            android.content.SharedPreferences prefs = esgramButton.getContext().getSharedPreferences("esgram", 0);
            esgramButton.post(() -> {
                if (getParentActivity() == null || !esgramButton.isShown() || prefs.getBoolean("intro_seen", false)) return;
                new android.app.AlertDialog.Builder(getParentActivity()).setTitle("Добро пожаловать в Esgram")
                    .setMessage("Esgram использует Telegram API. Для мута, клона и стилей в личных чатах подключите @esgrambot в настройках Telegram для бизнеса.")
                    .setPositiveButton("Открыть бота", (d, w) -> openBot.run()).setNegativeButton("Закрыть", null)
                    .setOnDismissListener(d -> prefs.edit().putBoolean("intro_seen", true).apply()).show();
            });
        }''')
dialogs_file = ui / "DialogsActivity.java"
# Refresh the previously installed owner button when rebuilding an existing checkout.
dialogs_text = dialogs_file.read_text(encoding="utf8")
old_owner = '        if (!onlySelect && folderId == 0 && org.telegram.messenger.BuildVars.ESGRAM_OWNER_ID > 0'
if old_owner in dialogs_text:
    start = dialogs_text.index(old_owner)
    end = dialogs_text.index("\n        }", start) + len("\n        }")
    dialogs_file.write_text(dialogs_text[:start] + dialogs_text[end + 1:], encoding="utf8")
insert(dialogs_file, '''        if (!onlySelect && folderId == 0 && org.telegram.messenger.BuildVars.ESGRAM_OWNER_ID > 0
                && getUserConfig().getClientUserId() == org.telegram.messenger.BuildVars.ESGRAM_OWNER_ID) {
            View adminButton = menu.addItem(9902, R.drawable.msg_settings_old);
            adminButton.setContentDescription("Админ-панель Esgram");
            adminButton.setOnClickListener(v -> {
                if (getUserConfig().getClientUserId() == org.telegram.messenger.BuildVars.ESGRAM_OWNER_ID) {
                    adminButton.setEnabled(false);
                    getMessagesController().getUserNameResolver().resolve("esgrambot", peer -> {
                        adminButton.setEnabled(true);
                        if (!adminButton.isShown() || getUserConfig().getClientUserId() != org.telegram.messenger.BuildVars.ESGRAM_OWNER_ID) return;
                        TLRPC.User bot = peer == null || peer <= 0 ? null : getMessagesController().getUser(peer);
                        if (bot == null || !bot.bot) {
                            android.widget.Toast.makeText(v.getContext(), "Не удалось открыть @esgrambot", android.widget.Toast.LENGTH_SHORT).show();
                            return;
                        }
                        Bundle args = new Bundle();
                        args.putLong("user_id", bot.id);
                        if (presentFragment(new ChatActivity(args))) {
                            getSendMessagesHelper().sendMessage(org.telegram.messenger.SendMessagesHelper.SendMessageParams.of("/admin", bot.id));
                        }
                    });
                }
            });
        }''')
(src / "res/drawable/esgram_mark.xml").write_text('''<vector xmlns:android="http://schemas.android.com/apk/res/android" android:width="24dp" android:height="24dp" android:viewportWidth="24" android:viewportHeight="24">
<path android:fillColor="#159C69" android:pathData="M3,3h18v18H3z"/>
<path android:fillColor="#FFFFFF" android:pathData="M7,6h10v3H10v2h6v2h-6v2h7v3H7z"/>
</vector>''', encoding="utf8")
activity = src / "java/esgram/local/ArchiveActivity.java"
activity.parent.mkdir(parents=True, exist_ok=True)
activity.write_bytes(Path(__file__).with_name("ArchiveActivity.java").read_bytes())
manifest = src / "AndroidManifest.xml"
content = manifest.read_text(encoding="utf8")
if "esgram.local.ArchiveActivity" not in content:
    if "</application>" not in content:
        raise SystemExit("Missing application element in Android manifest")
    manifest.write_text(content.replace("</application>", '<activity android:name="esgram.local.ArchiveActivity" android:exported="false" />\n    </application>'), encoding="utf8")

# Keep the upstream Java namespace; use a separate Android installation ID.
properties = root / "gradle.properties"
props = properties.read_text(encoding="utf8")
properties.write_text(re.sub(r"(?m)^APP_PACKAGE=.*$", "APP_PACKAGE=app.esgram.messenger", props), encoding="utf8")
for path in [manifest, *(root / "TMessagesProj/config").rglob("AndroidManifest*.xml")]:
    xml = path.read_text(encoding="utf8")
    xml = re.sub(r'android:label="@string/AppName(?:Beta)?"', 'android:label="Esgram"', xml)
    xml = re.sub(r'(android:(?:icon|roundIcon))="@mipmap/(?:ic|icon_\d+)_launcher(?:_round)?"',
                 r'\1="@drawable/esgram_mark"', xml)
    path.write_text(xml, encoding="utf8")

