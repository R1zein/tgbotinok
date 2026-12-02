package esgram.local;

import android.app.AlertDialog;
import android.content.Context;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.telegram.messenger.AndroidUtilities;
import org.telegram.messenger.BuildVars;
import org.telegram.messenger.SendMessagesHelper;
import org.telegram.messenger.UserConfig;
import org.telegram.tgnet.TLRPC;
import org.telegram.tgnet.tl.TL_keyboard;
import org.telegram.ui.ActionBar.BaseFragment;

import java.nio.charset.StandardCharsets;

public final class OwnerPanel {
    private final BaseFragment host;
    private final AlertDialog dialog;
    private final LinearLayout body;
    private long peer;
    private int generation;
    private int lastId;
    private String inputAction = "";

    public static void open(BaseFragment host) {
        if (host.getParentActivity() != null && BuildVars.ESGRAM_OWNER_ID > 0
                && host.getUserConfig().getClientUserId() == BuildVars.ESGRAM_OWNER_ID) {
            new OwnerPanel(host).start();
        }
    }

    private OwnerPanel(BaseFragment host) {
        this.host = host;
        Context context = host.getParentActivity();
        ScrollView scroll = new ScrollView(context);
        body = new LinearLayout(context);
        body.setOrientation(LinearLayout.VERTICAL);
        int pad = AndroidUtilities.dp(16);
        body.setPadding(pad, pad, pad, pad);
        scroll.addView(body);
        dialog = new AlertDialog.Builder(context).setTitle("Админ-панель Esgram")
                .setView(scroll).setNegativeButton("Закрыть", null).create();
    }

    private boolean active() {
        return dialog.isShowing() && host.getParentActivity() != null
                && host.getCurrentAccount() == UserConfig.selectedAccount
                && host.getUserConfig().getClientUserId() == BuildVars.ESGRAM_OWNER_ID;
    }

    private void label(String text) {
        body.removeAllViews();
        TextView view = new TextView(body.getContext());
        view.setText(text);
        view.setTextIsSelectable(true);
        body.addView(view);
    }

    private void button(String text, Runnable click) {
        Button btn = new Button(body.getContext());
        btn.setText(text);
        btn.setAllCaps(false);
        btn.setOnClickListener(v -> { if (active()) click.run(); });
        body.addView(btn);
    }

    private void start() {
        host.showDialog(dialog);
        label("Загрузка панели…");
        host.getMessagesController().getUserNameResolver().resolve("esgrambot", id -> {
            if (!active()) return;
            TLRPC.User bot = id == null ? null : host.getMessagesController().getUser(id);
            if (bot == null || !bot.bot) {
                label("Не удалось подключиться к @esgrambot.");
                return;
            }
            peer = id;
            history(true, 0, ++generation);
        });
    }

    private void send(String text) {
        host.getSendMessagesHelper().sendMessage(SendMessagesHelper.SendMessageParams.of(text, peer));
        label("Ожидание ответа…");
        int token = ++generation;
        AndroidUtilities.runOnUIThread(() -> history(false, 0, token), 500);
    }

    private void history(boolean baseline, int attempt, int token) {
        if (!active() || generation != token) return;
        TLRPC.TL_messages_getHistory req = new TLRPC.TL_messages_getHistory();
        req.peer = host.getMessagesController().getInputPeer(peer);
        req.limit = 12;
        host.getConnectionsManager().sendRequest(req, (result, error) -> AndroidUtilities.runOnUIThread(() -> {
            if (!active() || token != generation) return;
            if (!(result instanceof TLRPC.messages_Messages)) {
                label("Не удалось загрузить панель.");
                button("Повторить загрузку", () -> history(baseline, 0, ++generation));
                return;
            }
            for (TLRPC.Message m : ((TLRPC.messages_Messages) result).messages) {
                if (baseline) { lastId = Math.max(lastId, m.id); continue; }
                if (!m.out && m.id >= lastId && m.message != null) {
                    lastId = m.id;
                    render(m);
                    return;
                }
            }
            if (baseline) { lastId++; send("/admin"); return; }
            if (attempt < 8) {
                AndroidUtilities.runOnUIThread(() -> history(false, attempt + 1, token), 1000);
            } else {
                label("Ответ пока не получен.");
                button("Проверить ответ", () -> history(false, 0, ++generation));
            }
        }));
    }

    private void render(TLRPC.Message message) {
        label(message.message);
        if (message.reply_markup instanceof TLRPC.TL_replyInlineMarkup) {
            for (TL_keyboard.KeyboardInlineButtonRow row : ((TLRPC.TL_replyInlineMarkup) message.reply_markup).rows) {
                for (TL_keyboard.KeyboardInlineButton key : row.buttons) {
                    if (!(key.type instanceof TL_keyboard.TL_inlineButtonTypeCallback)) continue;
                    byte[] data = ((TL_keyboard.TL_inlineButtonTypeCallback) key.type).data;
                    String action = new String(data, StandardCharsets.UTF_8);
                    if (action.startsWith("adm:")) button(key.text, () -> invoke(message.id, action, data));
                }
            }
        }
        if (!inputAction.isEmpty()) {
            EditText input = new EditText(body.getContext());
            input.setHint(inputAction.equals("adm:ban") ? "Telegram ID или @username" : "Текст сообщения");
            body.addView(input);
            button("Отправить", () -> {
                String text = input.getText().toString().trim();
                if (text.isEmpty()) return;
                new AlertDialog.Builder(body.getContext()).setMessage("Отправить выбранное действие?")
                        .setNegativeButton("Отмена", null).setPositiveButton("Отправить", (d, w) -> {
                            if (!active()) return;
                            if (!inputAction.startsWith("adm:sg:")) inputAction = "";
                            lastId = message.id + 1;
                            send(text);
                        }).show();
            });
        }
        if (message.reply_markup == null) button("Главное меню", () -> {
            inputAction = ""; lastId = message.id + 1; send("/admin");
        });
    }

    private void invoke(int messageId, String action, byte[] data) {
        label("Выполняется…");
        int token = ++generation;
        TLRPC.TL_messages_getBotCallbackAnswer req = new TLRPC.TL_messages_getBotCallbackAnswer();
        req.peer = host.getMessagesController().getInputPeer(peer);
        req.msg_id = messageId;
        req.flags = 1;
        req.data = data;
        host.getConnectionsManager().sendRequest(req, (answer, error) -> AndroidUtilities.runOnUIThread(() -> {
            if (!active() || generation != token) return;
            if (error != null || (answer instanceof TLRPC.TL_messages_botCallbackAnswer
                    && ((TLRPC.TL_messages_botCallbackAnswer) answer).message != null)) {
                label(error != null ? "Не удалось подтвердить действие." : ((TLRPC.TL_messages_botCallbackAnswer) answer).message);
                button("Обновить панель", () -> history(false, 0, ++generation));
                return;
            }
            inputAction = action.equals("adm:ban") || action.equals("adm:bc") || action.startsWith("adm:sg:") ? action : "";
            history(false, 0, token);
        }));
    }
}
