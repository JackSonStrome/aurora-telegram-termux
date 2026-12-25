from __future__ import annotations

import asyncio
import logging
import os
import secrets
from urllib.parse import urlencode
from pathlib import Path
from aiogram.types import CopyTextButton, FSInputFile, ReplyKeyboardMarkup, KeyboardButton
import re
import sqlite3
import time
from contextlib import suppress
from decimal import Decimal, ROUND_HALF_UP
from html import escape
from string import Formatter

import httpx
from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter, TelegramMigrateToChat
from time import monotonic
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.fsm.strategy import FSMStrategy
from aiogram.types import (CallbackQuery, ErrorEvent, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message, PreCheckoutQuery)

from bot import AmountUnavailable, CONFIRMATIONS, DAILY_GIFT, HOUR, LEVELS, LOG, NETWORKS, Config, DB, Payments, load_config

# Order of names: en, fr, es, ru, de, tr, ar. Replace sample deliveries before launch.
POINTS_PER_USD = 10

NAMES = {
    "starter": ("📘", "Starter Pack", "Pack de démarrage", "Paquete inicial", "Стартовый набор", "Startpaket", "Başlangıç Paketi", "حزمة البداية"),
    "templates": ("📄", "Templates", "Modèles", "Plantillas", "Шаблоны", "Vorlagen", "Şablonlar", "القوالب"),
    "guides": ("📚", "Guides", "Guides", "Guías", "Руководства", "Anleitungen", "Rehberler", "الأدلة"),
    "creative": ("🎨", "Creative Pack", "Pack créatif", "Paquete creativo", "Творческий набор", "Kreativpaket", "Tasarım Paketi", "حزمة الإبداع"),
    "study": ("📝", "Study Pack", "Pack d’étude", "Paquete de estudio", "Учебный набор", "Lernpaket", "Çalışma Paketi", "حزمة الدراسة"),
    "tools": ("🧰", "Tools", "Outils", "Herramientas", "Инструменты", "Werkzeuge", "Araçlar", "الأدوات"),
    "premium": ("💎", "Premium Pack", "Pack premium", "Paquete prémium", "Премиум-набор", "Premiumpaket", "Premium Paket", "الحزمة المميزة"),
    "bundle": ("🎁", "Complete Bundle", "Pack complet", "Paquete completo", "Полный комплект", "Komplettpaket", "Tam Paket", "الحزمة الكاملة"),
}
CATEGORIES = {
    "starter": {"minimum": 1, "delivery": {}},
    "templates": {"minimum": 5, "delivery": {}},
    "guides": {"minimum": 10, "delivery": {}},
    "creative": {"minimum": 15, "delivery": {}},
    "study": {"minimum": 20, "delivery": {}},
    "tools": {"minimum": 25, "delivery": {}},
    "premium": {"minimum": 35, "delivery": {}},
    "bundle": {"minimum": 50, "delivery": {}},
}

LANGS = {"en": "🇬🇧 English", "fr": "🇫🇷 Français", "es": "🇪🇸 Español", "ru": "🇷🇺 Русский",
         "de": "🇩🇪 Deutsch", "tr": "🇹🇷 Türkçe", "ar": "🇸🇦 العربية"}
KEYS = """category method network amount vip rate invoice pay receive amount_copy address_copy
valid exact fee confirmations finalized card_exact check contact card pending unavailable
expired paid empty support terms start checkout sample""".split()
COPY = {
    "en": """Choose a category.
Choose a payment method.
Choose the coin and network.
How much do you want to pay in USD? Send a whole number from ${low} to ${high}.
Your VIP discount is {discount}%. Total after discount: ${usd}.
Rate: {rate} Stars per USD.
🪙 Invoice created
To pay: <b>{amount} {coin}</b> (${usd})
You will get: <b>{name}</b>
💰 Amount (tap to copy)
📍 Address (tap to copy)
⏳ Quote valid for 60 min. Matching closes after 120 min.
⚠️ Send EXACTLY the specified amount. It identifies your payment.
💸 Pay the network fee on top of the invoice amount.
✅ Credited automatically after {count} network confirmations.
✅ Credited automatically after Solana finalization.
Card purchases must arrive as the exact invoice amount.
✅ Check payment
💬 Contact us
💳 Card: {provider}
Payment is not confirmed yet.
This action is unavailable. Use /start to try again.
This invoice has expired. Contact support if you already paid.
Payment confirmed. Order {id}
You have no paid orders.
For payment support, contact @{support}.
Send the exact amount on the listed network. Delivery follows payment confirmation. Contact @{support} about payment problems or refunds.
Choose your language with /start.
This Stars invoice cannot be checked out. Create a new one with /start.
Sample delivery for {name}. Thank you for your purchase!""",
    "fr": """Choisissez une catégorie.
Choisissez un moyen de paiement.
Choisissez la devise et le réseau.
Quel montant souhaitez-vous payer en USD ? Envoyez un entier de ${low} à ${high}.
Votre remise VIP est de {discount} %. Total remisé : ${usd}.
Taux : {rate} Stars par USD.
🪙 Facture créée
À payer : <b>{amount} {coin}</b> (${usd})
Vous recevrez : <b>{name}</b>
💰 Montant (touchez pour copier)
📍 Adresse (touchez pour copier)
⏳ Devis valable 60 min. Détection pendant 120 min.
⚠️ Envoyez EXACTEMENT le montant indiqué. Il identifie votre paiement.
💸 Les frais de réseau s’ajoutent au montant de la facture.
✅ Crédit automatique après {count} confirmations réseau.
✅ Crédit automatique après finalisation sur Solana.
Les achats par carte doivent être reçus au montant exact de la facture.
✅ Vérifier le paiement
💬 Contacter l’assistance
💳 Carte : {provider}
Le paiement n’est pas encore confirmé.
Cette action est indisponible. Réessayez avec /start.
Cette facture a expiré. Si vous avez payé, contactez l’assistance.
Paiement confirmé. Commande {id}
Vous n’avez aucune commande payée.
Pour toute question de paiement, contactez @{support}.
Envoyez le montant exact sur le réseau indiqué. La livraison suit la confirmation du paiement. Contactez @{support} pour tout problème ou remboursement.
Choisissez votre langue avec /start.
Cette facture Stars ne peut pas être payée. Créez-en une nouvelle avec /start.
Livraison de démonstration pour {name}. Merci de votre achat !""",
    "es": """Elige una categoría.
Elige un método de pago.
Elige la moneda y la red.
¿Cuánto quieres pagar en USD? Envía un número entero entre ${low} y ${high}.
Tu descuento VIP es del {discount} %. Total con descuento: ${usd}.
Tipo de cambio: {rate} Stars por USD.
🪙 Factura creada
Importe: <b>{amount} {coin}</b> (${usd})
Recibirás: <b>{name}</b>
💰 Importe (toca para copiar)
📍 Dirección (toca para copiar)
⏳ Cotización válida 60 min. Detección durante 120 min.
⚠️ Envía EXACTAMENTE el importe indicado. Identifica tu pago.
💸 Paga la comisión de red aparte.
✅ Acreditación automática tras {count} confirmaciones de red.
✅ Acreditación automática tras la finalización en Solana.
Las compras con tarjeta deben llegar por el importe exacto de la factura.
✅ Verificar pago
💬 Contactar con soporte
💳 Tarjeta: {provider}
El pago aún no se ha confirmado.
Esta acción no está disponible. Vuelve a intentarlo con /start.
Esta factura ha caducado. Si ya pagaste, contacta con soporte.
Pago confirmado. Pedido {id}
No tienes pedidos pagados.
Para ayuda con pagos, contacta con @{support}.
Envía el importe exacto en la red indicada. La entrega se realiza tras la confirmación del pago. Contacta con @{support} para problemas de pago o reembolsos.
Elige tu idioma con /start.
Esta factura de Stars no se puede pagar. Crea otra con /start.
Entrega de prueba para {name}. ¡Gracias por tu compra!""",
    "ru": """Выберите категорию.
Выберите способ оплаты.
Выберите валюту и сеть.
Сколько вы хотите заплатить в USD? Отправьте целое число от ${low} до ${high}.
Ваша VIP-скидка — {discount}%. Итого со скидкой: ${usd}.
Курс: {rate} Stars за USD.
🪙 Счёт создан
К оплате: <b>{amount} {coin}</b> (${usd})
Вы получите: <b>{name}</b>
💰 Сумма (нажмите, чтобы скопировать)
📍 Адрес (нажмите, чтобы скопировать)
⏳ Курс действует 60 мин. Поиск платежа ведётся 120 мин.
⚠️ Переведите ТОЧНО указанную сумму. По ней определяется ваш платёж.
💸 Комиссия сети оплачивается сверх суммы счёта.
✅ Автозачисление после {count} подтверждений сети.
✅ Автозачисление после финализации в Solana.
При оплате картой должна поступить точная сумма счёта.
✅ Проверить платёж
💬 Связаться с поддержкой
💳 Карта: {provider}
Платёж ещё не подтверждён.
Действие недоступно. Попробуйте снова через /start.
Срок счёта истёк. Если вы уже заплатили, обратитесь в поддержку.
Платёж подтверждён. Заказ {id}
У вас пока нет оплаченных заказов.
Поддержка по оплате: @{support}.
Переведите точную сумму в указанной сети. Заказ доступен после подтверждения платежа. По вопросам платежей и возвратов обращайтесь к @{support}.
Выберите язык с помощью /start.
Этот счёт Stars нельзя оплатить. Создайте новый через /start.
Пример доставки для «{name}». Спасибо за покупку!""",
    "de": """Wähle eine Kategorie.
Wähle eine Zahlungsmethode.
Wähle Währung und Netzwerk.
Wie viel möchtest du in USD zahlen? Sende eine ganze Zahl von ${low} bis ${high}.
Dein VIP-Rabatt beträgt {discount} %. Gesamt nach Rabatt: ${usd}.
Kurs: {rate} Stars pro USD.
🪙 Rechnung erstellt
Zu zahlen: <b>{amount} {coin}</b> (${usd})
Du erhältst: <b>{name}</b>
💰 Betrag (zum Kopieren tippen)
📍 Adresse (zum Kopieren tippen)
⏳ Kurs 60 Min. gültig. Zahlungssuche bis 120 Min.
⚠️ Sende EXAKT den angegebenen Betrag. Er identifiziert deine Zahlung.
💸 Zahle die Netzwerkgebühr zusätzlich.
✅ Automatische Gutschrift nach {count} Netzwerkbestätigungen.
✅ Automatische Gutschrift nach Finalisierung auf Solana.
Bei Kartenzahlungen muss der exakte Rechnungsbetrag eingehen.
✅ Zahlung prüfen
💬 Support kontaktieren
💳 Karte: {provider}
Die Zahlung ist noch nicht bestätigt.
Diese Aktion ist nicht verfügbar. Versuche es erneut mit /start.
Diese Rechnung ist abgelaufen. Kontaktiere den Support, wenn du schon bezahlt hast.
Zahlung bestätigt. Bestellung {id}
Du hast keine bezahlten Bestellungen.
Bei Fragen zur Zahlung kontaktiere @{support}.
Sende den exakten Betrag im angegebenen Netzwerk. Die Lieferung erfolgt nach Zahlungsbestätigung. Wende dich bei Zahlungsproblemen oder Rückerstattungen an @{support}.
Wähle deine Sprache mit /start.
Diese Stars-Rechnung kann nicht bezahlt werden. Erstelle mit /start eine neue.
Beispiellieferung für {name}. Danke für deinen Einkauf!""",
    "tr": """Bir kategori seçin.
Bir ödeme yöntemi seçin.
Para birimini ve ağı seçin.
Kaç USD ödemek istiyorsunuz? ${low} ile ${high} arasında bir tam sayı gönderin.
VIP indiriminiz %{discount}. İndirimli toplam: ${usd}.
Kur: USD başına {rate} Stars.
🪙 Fatura oluşturuldu
Ödenecek: <b>{amount} {coin}</b> (${usd})
Alacağınız ürün: <b>{name}</b>
💰 Tutar (kopyalamak için dokunun)
📍 Adres (kopyalamak için dokunun)
⏳ Kur 60 dk geçerli. Ödeme 120 dk boyunca aranır.
⚠️ Belirtilen tutarı TAM OLARAK gönderin. Ödemeniz bu tutarla eşleştirilir.
💸 Ağ ücretini fatura tutarına ek olarak ödeyin.
✅ {count} ağ onayından sonra otomatik olarak işlenir.
✅ Solana kesinleşmesinden sonra otomatik olarak işlenir.
Kartla alımlarda faturadaki tutarın tamamı eksiksiz ulaşmalıdır.
✅ Ödemeyi kontrol et
💬 Destekle iletişime geç
💳 Kart: {provider}
Ödeme henüz onaylanmadı.
Bu işlem kullanılamıyor. /start ile tekrar deneyin.
Faturanın süresi doldu. Ödeme yaptıysanız destekle iletişime geçin.
Ödeme onaylandı. Sipariş {id}
Ödenmiş siparişiniz yok.
Ödeme desteği için @{support} ile iletişime geçin.
Belirtilen ağda tam tutarı gönderin. Ödeme onaylandıktan sonra teslimat yapılır. Ödeme sorunları veya iadeler için @{support} ile iletişime geçin.
Dil seçmek için /start kullanın.
Bu Stars faturası ödenemiyor. /start ile yeni bir fatura oluşturun.
{name} için örnek teslimat. Alışverişiniz için teşekkürler!""",
    "ar": """اختر فئة.
اختر طريقة الدفع.
اختر العملة والشبكة.
كم تريد أن تدفع بالدولار؟ أرسل عددًا صحيحًا بين ${low} و${high}.
خصم كبار العملاء {discount}٪. الإجمالي بعد الخصم: ${usd}.
السعر: {rate} من نجوم تيليجرام لكل دولار.
🪙 تم إنشاء الفاتورة
المبلغ المطلوب: <b>{amount} {coin}</b> (${usd})
ستحصل على: <b>{name}</b>
💰 المبلغ (اضغط للنسخ)
📍 العنوان (اضغط للنسخ)
⏳ السعر صالح لمدة 60 دقيقة. تستمر مطابقة الدفع 120 دقيقة.
⚠️ أرسل المبلغ المحدد بالضبط. يُستخدم هذا المبلغ للتعرف على دفعتك.
💸 ادفع رسوم الشبكة إضافةً إلى مبلغ الفاتورة.
✅ تُعتمد الدفعة تلقائيًا بعد {count} تأكيدات على الشبكة.
✅ تُعتمد الدفعة تلقائيًا عند اكتمال المعاملة على سولانا.
يجب أن يصل المبلغ المطابق للفاتورة تمامًا عند الشراء بالبطاقة.
✅ تحقق من الدفع
💬 تواصل مع الدعم
💳 البطاقة: {provider}
لم يتم تأكيد الدفع بعد.
هذا الإجراء غير متاح. حاول مجددًا عبر /start.
انتهت صلاحية الفاتورة. تواصل مع الدعم إذا دفعت بالفعل.
تم تأكيد الدفع. الطلب {id}
ليس لديك طلبات مدفوعة.
للمساعدة في الدفع تواصل مع @{support}.
أرسل المبلغ المحدد على الشبكة المذكورة. يتم التسليم بعد تأكيد الدفع. تواصل مع @{support} لمشكلات الدفع أو استرداد المبلغ.
اختر لغتك عبر /start.
لا يمكن دفع فاتورة النجوم هذه. أنشئ فاتورة جديدة عبر /start.
تسليم تجريبي لـ {name}. شكرًا على شرائك!""",
}

ORDER_LABEL = {
    "en": "Your paid orders", "fr": "Vos commandes payées", "es": "Tus pedidos pagados",
    "ru": "Ваши оплаченные заказы", "de": "Deine bezahlten Bestellungen",
    "tr": "Ödenmiş siparişleriniz", "ar": "طلباتك المدفوعة",
}
CATEGORY_LABEL = {
    "en": "Cat {n}", "fr": "Cat. {n}", "es": "Cat. {n}", "ru": "Категория {n}",
    "de": "Kategorie {n}", "tr": "Kategori {n}", "ar": "الفئة {n}",
}
HUB = {
    "en": "Balance|Profile|Stream|Top up|Choose the matching symbol|Try again|Spent|Friends|Invite friends|Photo|Video|Missing|Buy|No media available|Checking payment…|Credits|Choose language",
    "fr": "Solde|Profil|Flux|Recharger|Choisissez le symbole indiqué|Réessayez|Dépensé|Amis|Inviter des amis|Photo|Vidéo|Manque|Acheter|Aucun média disponible|Vérification du paiement…|Crédits|Choisissez la langue",
    "es": "Saldo|Perfil|Contenido|Recargar|Elige el símbolo indicado|Inténtalo otra vez|Gastado|Amigos|Invitar amigos|Foto|Vídeo|Faltan|Comprar|No hay contenido|Verificando el pago…|Créditos|Elige el idioma",
    "ru": "Баланс|Профиль|Лента|Пополнить|Выберите указанный символ|Попробуйте ещё раз|Потрачено|Друзья|Пригласить друзей|Фото|Видео|Не хватает|Купить|Нет доступных материалов|Проверяем платёж…|Кредиты|Выберите язык",
    "de": "Guthaben|Profil|Medien|Aufladen|Wähle das passende Symbol|Noch einmal|Ausgegeben|Freunde|Freunde einladen|Foto|Video|Fehlend|Kaufen|Keine Medien verfügbar|Zahlung wird geprüft…|Punkte|Sprache wählen",
    "tr": "Bakiye|Profil|Akış|Yükle|Eşleşen simgeyi seçin|Tekrar deneyin|Harcanan|Arkadaşlar|Arkadaş davet et|Fotoğraf|Video|Eksik|Satın al|Medya yok|Ödeme kontrol ediliyor…|Kredi|Dil seçin",
    "ar": "الرصيد|الملف الشخصي|المحتوى|شحن|اختر الرمز المطابق|حاول مجددًا|المنفق|الأصدقاء|دعوة الأصدقاء|صورة|فيديو|المتبقي|شراء|لا توجد وسائط|جارٍ التحقق من الدفع…|أرصدة|اختر اللغة",
}
WORDS = {lang: dict(zip(
    "balance profile stream topup match retry spent friends invite photo video missing buy empty checking credits language".split(),
    line.split("|"), strict=True)) for lang, line in HUB.items()}
PHOTO_NOTES = {
    "en": "Thank you for your purchase!\nEnjoy your new photo.\nWith love, AURORA ✨",
    "fr": "Merci pour votre achat !\nProfitez de votre nouvelle photo.\nAvec amour, AURORA ✨",
    "es": "¡Gracias por tu compra!\nDisfruta de tu nueva foto.\nCon cariño, AURORA ✨",
    "ru": "Спасибо за покупку!\nНаслаждайтесь новым фото.\nС любовью, AURORA ✨",
    "de": "Danke für deinen Kauf!\nViel Freude mit deinem neuen Foto.\nAlles Liebe, AURORA ✨",
    "tr": "Satın aldığın için teşekkürler!\nYeni fotoğrafının keyfini çıkar.\nSevgilerle, AURORA ✨",
    "ar": "شكرًا لشرائك!\nاستمتع بصورتك الجديدة.\nمع الحب، AURORA ✨",
}


def photo_caption(kind: str, lang: str) -> dict:
    if kind != "photo":
        return {}
    note = PHOTO_NOTES.get(lang, PHOTO_NOTES["en"])
    return {"caption": f"<tg-spoiler>{note}</tg-spoiler>", "parse_mode": ParseMode.HTML,
            "show_caption_above_media": False}


STREAM_COPY = {
    "en": ("Photo or video", "Choose a format to receive the next item in upload order for 1 ❄️."),
    "fr": ("Photo ou vidéo", "Choisissez un format pour recevoir le contenu suivant pour 1 ❄️."),
    "es": ("Foto o vídeo", "Elige un formato para recibir el siguiente contenido por 1 ❄️."),
    "ru": ("Фото или видео", "Выберите формат, чтобы получить следующее фото или видео за 1 ❄️."),
    "de": ("Foto oder Video", "Wähle ein Format für das nächste Foto oder Video für 1 ❄️."),
    "tr": ("Fotoğraf veya video", "1 ❄️ karşılığında sıradaki içerik almak için bir tür seçin."),
    "ar": ("صورة أو فيديو", "اختر نوع المحتوى للحصول على صورة أو فيديو تالي مقابل 1 ❄️."),
}
NAV = {lang: {f"{icon} {words[key]}": key for icon, key in
              zip("💎👤🎬❄", ("balance", "profile", "stream", "topup"))}
       for lang, words in WORDS.items()}
AWARDS = {lang: dict(zip(
    "awards levels achievements catalog special purchases level claim claimed locked remaining either unlocked items".split(),
    line.split("|"), strict=True)) for lang,line in {
    "en": "My awards|Referral rewards|Achievements|Catalog|Special collection|My purchases|Level|Claim|Claimed|Locked|Remaining|Complete either goal to unlock the collection|Unlocked|Items",
    "fr": "Mes récompenses|Parrainage|Succès|Catalogue|Collection spéciale|Mes achats|Niveau|Recevoir|Reçu|Verrouillé|Restant|Atteignez un des deux objectifs pour débloquer la collection|Débloqué|Articles",
    "es": "Mis premios|Recompensas por invitación|Logros|Catálogo|Colección especial|Mis compras|Nivel|Reclamar|Recibido|Bloqueado|Faltan|Cumple una de las dos metas para desbloquear la colección|Desbloqueado|Artículos",
    "ru": "Мои награды|За приглашения|Достижения|Каталог|Особая коллекция|Мои покупки|Уровень|Получить|Получено|Закрыто|Осталось|Выполните одну из двух целей, чтобы открыть коллекцию|Открыто|Товары",
    "de": "Prämien|Empfehlungsprämien|Erfolge|Katalog|Sonderkollektion|Meine Käufe|Stufe|Abholen|Erhalten|Gesperrt|Verbleibend|Erreiche eines der beiden Ziele für die Kollektion|Freigeschaltet|Artikel",
    "tr": "Ödüllerim|Davet ödülleri|Başarılar|Katalog|Özel koleksiyon|Alışverişlerim|Seviye|Al|Alındı|Kilitli|Kalan|Koleksiyonu açmak için iki hedeften birine ulaşın|Açıldı|Ürünler",
    "ar": "جوائزي|مكافآت الدعوات|الإنجازات|الكتالوج|المجموعة الخاصة|مشترياتي|المستوى|استلام|تم الاستلام|مغلق|المتبقي|حقق أحد الهدفين لفتح المجموعة|مفتوح|العناصر",
}.items()}
for code, labels in NAV.items():
    labels["🎬 " + STREAM_COPY[code][0]] = "stream"
    labels["👥 " + WORDS[code]["invite"]] = "invite"
    labels["🏆 " + AWARDS[code]["awards"]] = "awards"
    labels["🗂 " + AWARDS[code]["catalog"]] = "catalog"


def validate_catalog() -> dict[str, dict[str, str]]:
    if (any(set(labels) != set(LANGS) for labels in
            (COPY, ORDER_LABEL, CATEGORY_LABEL, WORDS, PAY_TEXT, REWARD_TEXT, EXTRAS, STREAM_COPY, AWARDS))
            or set(NAMES) != set(CATEGORIES)):
        raise ValueError("Missing language or category configuration")
    translations = {
        lang: dict(zip(KEYS, lines.splitlines(), strict=True)) for lang, lines in COPY.items()
    }
    for lang, strings in translations.items():
        for key, value in strings.items():
            fields = {field for _, field, _, _ in Formatter().parse(value) if field}
            expected = {field for _, field, _, _ in Formatter().parse(translations["en"][key]) if field}
            if not value or fields != expected:
                raise ValueError(f"Invalid translation: {lang}/{key}")
    for key, category in CATEGORIES.items():
        payloads = category["delivery"]
        if (len(NAMES[key]) != len(LANGS) + 1 or not all(NAMES[key])
                or not isinstance(category["minimum"], int)
                or not 1 <= category["minimum"] <= 200
                or (payloads and (set(payloads) != set(LANGS)
                                  or any(not 1 <= len(item) <= 3900 for item in payloads.values())))):
            raise ValueError(f"Invalid category configuration: {key}")
    return translations




def tr(lang: str, key: str, **values: object) -> str:
    return TEXT[lang][key].format(**values)


def category_name(lang: str, key: str) -> str:
    if key == "credits":
        return "❄️ " + WORDS[lang]["credits"]
    icon, *names = NAMES[key]
    return f"{icon} {names[list(LANGS).index(lang)]}"


def keyboard(buttons: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[button] for button in buttons])


def callback(label: str, action: str, value: str) -> InlineKeyboardButton:
    style = None
    if action == "hub":
        style = {"photo": "success", "video": "primary", "topup": "danger",
                 "stream": "success", "daily": "success", "catalog": "primary",
                 "awards": "primary", "orders": "success", "purchases": "success",
                 "history": "primary", "photo_list": "success", "video_list": "primary",
                 "achievements": "primary"}.get(value.split(":")[0])
    elif action == "check":
        style = "success"
    return InlineKeyboardButton(text=label, callback_data=f"{action}:{value}", style=style)


def stream_controls(lang: str) -> InlineKeyboardMarkup:
    words = WORDS[lang]
    return InlineKeyboardMarkup(inline_keyboard=[
        [callback(f"📷 {words['photo']} · 1 ❄️", "hub", "photo"),
         callback(f"🎬 {words['video']} · 1 ❄️", "hub", "video")],
        [callback(f"❄️ {words['topup']}", "hub", "topup")],
    ])


def menu(action: str, labels: dict[str, str]) -> InlineKeyboardMarkup:
    return keyboard([callback(label, action, key) for key, label in labels.items()])


PAY_TEXT = {
    "en": ("Choose a pack", "Custom amount", "Main menu", "Network unavailable. Try again."),
    "fr": ("Choisissez un pack", "Montant libre", "Menu principal", "Réseau indisponible. Réessayez."),
    "es": ("Elige un paquete", "Otro importe", "Menú principal", "Red no disponible. Inténtalo otra vez."),
    "ru": ("Выберите пакет", "Своя сумма", "Главное меню", "Сеть недоступна. Повторите попытку."),
    "de": ("Paket wählen", "Eigener Betrag", "Hauptmenü", "Netzwerk nicht verfügbar. Erneut versuchen."),
    "tr": ("Paket seçin", "Özel tutar", "Ana menü", "Ağ kullanılamıyor. Tekrar deneyin."),
    "ar": ("اختر باقة", "مبلغ مخصص", "القائمة الرئيسية", "الشبكة غير متاحة. حاول مجددًا."),
}


REWARD_TEXT = {
    "en": ("Incorrect. Try again!", "Correct! 15 points added to your account."),
    "fr": ("Incorrect. Réessayez !", "Bravo ! 15 points ajoutés à votre compte."),
    "es": ("Incorrecto. ¡Inténtalo de nuevo!", "¡Correcto! Se añadieron 15 puntos a tu cuenta."),
    "ru": ("Неверно. Попробуйте ещё раз!", "Верно! Вам начислено 15 баллов."),
    "de": ("Falsch. Versuche es erneut!", "Richtig! Dir wurden 15 Punkte gutgeschrieben."),
    "tr": ("Yanlış. Tekrar deneyin!", "Doğru! Hesabınıza 15 puan eklendi."),
    "ar": ("إجابة خاطئة. حاول مجددًا!", "إجابة صحيحة! أُضيفت 15 نقطة إلى حسابك."),
}

EXTRAS = {lang: dict(zip("daily history welcome returned refund claimed empty".split(),
                         line.split("|"), strict=True)) for lang, line in {
    "en": "Daily gift|Points history|Welcome gift|Points restored|Refund|Already claimed. Resets at 00:00 UTC.|No recent activity yet.",
    "fr": "Cadeau du jour|Historique des points|Bienvenue|Points rendus|Remboursement|Déjà reçu. Retour à 00:00 UTC.|Aucune activité récente.",
    "es": "Regalo diario|Historial de puntos|Bienvenida|Puntos devueltos|Reembolso|Ya recibido. Vuelve a las 00:00 UTC.|Sin actividad reciente.",
    "ru": "Подарок дня|История баллов|Приветственный бонус|Баллы возвращены|Возврат|Уже получено. Обновление в 00:00 UTC.|Нет недавних операций.",
    "de": "Tagesgeschenk|Punkteverlauf|Willkommensbonus|Punkte zurück|Erstattung|Bereits abgeholt. Ab 00:00 UTC wieder verfügbar.|Keine aktuellen Aktivitäten.",
    "tr": "Günlük hediye|Puan geçmişi|Hoş geldin hediyesi|Puanlar geri verildi|İade|Bugün alındı. 00:00 UTC’de yenilenir.|Henüz işlem yok.",
    "ar": "هدية اليوم|سجل النقاط|هدية الترحيب|نقاط مستعادة|استرداد|تم الاستلام. تتجدد الهدية الساعة 00:00 UTC.|لا يوجد نشاط حديث.",
}.items()}

TEXT = validate_catalog()


class Buying(StatesGroup):
    language = State()
    welcome = State()
    category = State()
    network = State()
    amount = State()


class Shop:
    def __init__(self, cfg: Config, db: DB, payments: Payments, bot: Bot):
        self.cfg, self.db, self.payments, self.bot = cfg, db, payments, bot
        self.crypto = {key: NETWORKS[key] for key, address in cfg.addresses.items()
                       if cfg.enable_crypto and address and key in {"btc", "sol", "eth", "bsc", "xmr"}}
        self.delivery_lock = asyncio.Lock()
        self.check_locks = [asyncio.Lock() for _ in range(64)]
        self.scans: dict[str, asyncio.Task] = {}
        self.router = Router()
        self.libraries = {kind: int(os.getenv(f"{kind.upper()}_GROUP_ID") or 0)
                          for kind in ("photo", "video")}
        self.uploads = Router()
        self.sources = self.libraries.copy()
        self.upload_until = 0.0
        self.uploads.message.register(self.migrated, F.migrate_to_chat_id)
        self.uploads.message.register(self.index_media, F.chat.type.in_({ChatType.GROUP, ChatType.SUPERGROUP}),
                                       F.from_user.id == cfg.admin, F.photo | F.video)
        self.router.message.filter(F.chat.type == ChatType.PRIVATE)
        self.router.callback_query.filter(F.message.chat.type == ChatType.PRIVATE)
        self.router.errors.register(self.handle_error)
        self.router.message.register(self.success, F.successful_payment)
        self.router.message.register(self.refund_receipt, F.refunded_payment)
        self.router.message.register(self.navigate, F.text.in_({label for nav in NAV.values() for label in nav}))
        self.router.callback_query.register(self.hub_action, F.data.startswith("hub:"))
        self.router.message.register(self.start, Command("start"))
        self.router.message.register(self.catalog, Command("catalog"))
        self.router.message.register(self.ignore_command, Buying.amount, F.text.startswith("/"))
        for name, handler in {
            "myorders": self.orders, "paysupport": self.info,
            "terms": self.info, "stats": self.stats, "broadcast": self.broadcast,
            "refund": self.refund,
        }.items():
            self.router.message.register(handler, Command(name))
        self.router.message.register(self.upload_mode, F.from_user.id == cfg.admin, Command("upload", "done"))
        self.router.message.register(self.private_import, F.from_user.id == cfg.admin, F.photo | F.video)
        self.router.message.register(self.amount, Buying.amount)
        self.router.callback_query.register(self.language, Buying.language, F.data.startswith("lang:"))
        self.router.callback_query.register(self.choose_category, Buying.category, F.data.startswith("cat:"))
        self.router.callback_query.register(self.choose_network, Buying.network, F.data.startswith("net:"))
        self.router.callback_query.register(self.check_button, F.data.startswith("check:"))
        self.router.callback_query.register(self.replay, F.data.startswith("order:"))
        self.router.callback_query.register(self.stale)
        self.router.pre_checkout_query.register(self.checkout)

    def lang(self, user: int) -> str:
        return self.db.user(user) or "en"

    async def handle_error(self, event: ErrorEvent) -> bool:
        LOG.error("Update %s failed (%s)", event.update.update_id, type(event.exception).__name__)
        return True

    async def resolve_sources(self, bot: Bot) -> None:
        # Keep existing database keys stable when Telegram upgrades a group.
        for kind, chat in self.libraries.items():
            if not chat:
                continue
            try:
                await bot.get_chat_member(chat, self.cfg.admin)
            except TelegramMigrateToChat as exc:
                self.sources[kind] = exc.migrate_to_chat_id
            except TelegramAPIError:
                LOG.warning("Cannot verify %s group", kind)

    async def migrated(self, message: Message) -> None:
        for kind, chat in self.sources.items():
            if chat == message.chat.id:
                self.sources[kind] = message.migrate_to_chat_id

    async def upload_mode(self, message: Message, command: CommandObject) -> None:
        enabled = command.command == "upload"
        self.upload_until = monotonic() + 300 if enabled else 0
        await message.answer("Forward photos or videos here for the next 5 minutes. Each will be published to Stream. Send /done to stop." if enabled else "Uploads closed.")

    async def private_import(self, message: Message) -> None:
        if monotonic() >= self.upload_until:
            await message.answer("Send /upload first to publish media to Stream.")
            return
        await message.reply("✓ Saved to Stream" if self.store_media(message, private=True) else "Library unavailable.")

    def store_media(self, message: Message, private: bool = False) -> bool:
        kind = "photo" if message.photo else "video"
        if not self.libraries[kind] or (not private and message.chat.id != self.sources[kind]):
            return False
        item = message.photo[-1] if message.photo else message.video
        if not item:
            return False
        return self.db.update(
            """INSERT INTO library VALUES (?,?,?,?,?) ON CONFLICT(chat,kind,uid)
               DO UPDATE SET file_id=excluded.file_id,source=excluded.source""",
            (self.libraries[kind], kind, item.file_unique_id, item.file_id, message.message_id))

    async def index_media(self, message: Message) -> None:
        if self.store_media(message):
            await message.reply("✓ Added to Stream")

    async def ignore_command(self, message: Message) -> None:
        pass

    async def start(self, message: Message, state: FSMContext) -> None:
        await state.clear()
        user = message.from_user.id
        lang = self.lang(user)
        referral = re.search(r" ref_([0-9]{1,18})$", message.text or "")
        self.db.enroll(user, int(referral[1]) if referral else 0)
        await state.set_state(Buying.language)
        await self.language_menu(message, lang)

    async def language_menu(self, message: Message, lang: str) -> None:
        buttons = [callback(label, "lang", code) for code, label in LANGS.items()]
        await message.answer(f"✦  <b>AURORA</b>\n\n🌐  {WORDS[lang]['language']}", parse_mode=ParseMode.HTML,
                             reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[buttons[i:i+2] for i in range(0, len(buttons), 2)]))

    async def language(self, query: CallbackQuery, state: FSMContext) -> None:
        lang = query.data.split(":", 1)[1]
        if lang not in LANGS:
            await self.stale(query)
            return
        self.db.user(query.from_user.id, lang)
        await query.answer()
        user = query.from_user.id
        self.db.enroll(user)
        await state.clear()
        await query.message.edit_text(f"✓  {LANGS[lang]}")
        activated = self.db.conn.execute("SELECT activated FROM members WHERE user_id=?", (user,)).fetchone()[0]
        await state.set_state(Buying.welcome)
        await self.challenge(query.message, state, lang, reward=not activated)

    async def home(self, message: Message, user: int, lang: str) -> None:
        buttons = {
            page: KeyboardButton(text=label, style="success" if page in {"stream", "topup"} else "primary")
            for label, page in NAV[lang].items()
        }
        balance = self.db.wallet(user)[0]
        await message.answer(f"✦  <b>AURORA</b>\n\n{WORDS[lang]['balance']}   <b>{balance:,} ❄️</b>\n"
                             f"🎁  {EXTRAS[lang]['daily']}  →  {WORDS[lang]['profile']}  →  {AWARDS[lang]['awards']}",
                             parse_mode=ParseMode.HTML,
                             reply_markup=ReplyKeyboardMarkup(
                                 keyboard=[[buttons["stream"]],
                                           [buttons["profile"], buttons["catalog"]],
                                           [buttons["topup"]]],
                                 resize_keyboard=True,
                                 is_persistent=True))

    async def challenge(self, message: Message, state: FSMContext, lang: str, *, reward: bool) -> None:
        icons = secrets.SystemRandom().sample(["🌙", "⭐", "🍀", "🧊", "❄️", "💎"], 4)
        target = secrets.choice(icons)
        nonce = secrets.token_hex(4)
        await state.update_data(match=f"hub:pick:{nonce}:{target}", reward=reward)
        buttons = [callback(icon, "hub", f"pick:{nonce}:{icon}") for icon in icons]
        bonus = "   ·   🎁 15 ❄️" if reward else ""
        await message.answer(f"🧊  <b>AURORA</b>{bonus}\n\n"
                             f"{WORDS[lang]['match']}   {target}",
                             parse_mode=ParseMode.HTML,
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=[buttons[:2], buttons[2:]]))

    async def referral(self, user: int) -> str:
        bot = await self.bot.me()
        return f"https://t.me/{bot.username}?start=ref_{user}"

    @staticmethod
    def copy_link(lang: str, link: str) -> InlineKeyboardButton:
        labels = {"en": "Copy referral link", "fr": "Copier le lien de parrainage",
                  "es": "Copiar enlace de invitación", "ru": "Скопировать ссылку",
                  "de": "Einladungslink kopieren", "tr": "Davet bağlantısını kopyala",
                  "ar": "نسخ رابط الدعوة"}
        return InlineKeyboardButton(text=f"📋 {labels[lang]}", copy_text=CopyTextButton(text=link))

    def share(self, lang: str, link: str) -> InlineKeyboardButton:
        return InlineKeyboardButton(text="👥 " + WORDS[lang]["invite"],
                                    url="https://t.me/share/url?" + urlencode({"url": link}))

    async def navigate(self, message: Message, state: FSMContext) -> None:
        if await state.get_state() in (Buying.language.state, Buying.welcome.state):
            return
        user = message.from_user.id
        lang = self.lang(user)
        page = NAV[lang].get(message.text, "balance")
        if page in {"awards", "catalog"}:
            await state.clear()
            self.db.enroll(user)
            return await self.collection(message, user, lang, page)
        if page == "invite":
            link = await self.referral(user)
            return await message.answer(f"👥 {WORDS[lang]['invite']} · +30 ❄️\n<code>{escape(link)}</code>",
                                        parse_mode=ParseMode.HTML, disable_web_page_preview=True,
                                        reply_markup=keyboard([self.copy_link(lang, link), self.share(lang, link)]))
        if page == "profile":
            await state.clear()
            self.db.enroll(user)
            words = WORDS[lang]
            balance, spent, friends = self.db.wallet(user)
            link = await self.referral(user)
            name = escape(message.from_user.full_name)
            handle = f"  @{message.from_user.username}" if message.from_user.username else ""
            paid = self.db.conn.execute(
                "SELECT count(*) FROM invoices WHERE user_id=? AND status='paid'", (user,)
            ).fetchone()[0]
            progress = min(3, paid)
            tier = f"VIP   {'◆ ' * progress}{'◇ ' * (3-progress)}  {progress}/3"
            if progress == 3:
                discount = format((self.cfg.vip_discount * 100).normalize(), "f")
                tier += f"   ·   −{discount}% /catalog"
            await message.answer(
                f"✦  <b>AURORA</b>   /   {words['profile']}\n\n<b>{name}</b>{handle}\n"
                f"ID   <code>{user}</code>\n{LANGS[lang]}\n\n"
                f"{tier}\n{words['balance']}   <b>{balance:,} ❄️</b>\n"
                f"{words['spent']}   {spent} ❄️\n{words['friends']}   {friends}\n\n"
                f"👥 {words['invite']} · +30 ❄️\n<code>{escape(link)}</code>", disable_web_page_preview=True,
                parse_mode=ParseMode.HTML, reply_markup=keyboard([
                    self.copy_link(lang, link),
                    callback("🏆 " + AWARDS[lang]["awards"], "hub", "awards"),
                    callback("🎯 " + AWARDS[lang]["levels"], "hub", "level:1"),
                    callback("📊 " + EXTRAS[lang]["history"], "hub", "history"),
                    callback(ORDER_LABEL[lang], "hub", "orders"),
                    callback("🌐 " + words["language"], "hub", "language"),
                    self.share(lang, link),
                    InlineKeyboardButton(text=tr(lang, "contact"), url=f"https://t.me/{self.cfg.support}"),
                ]))
            return
        await self.section(message, state, user, lang, page)

    async def catalog(self, message: Message, state: FSMContext) -> None:
        if await state.get_state() in (Buying.language.state, Buying.welcome.state):
            return
        await state.clear()
        user = message.from_user.id
        lang = self.lang(user)
        self.db.enroll(user)
        await self.collection(message, user, lang, "catalog")

    async def section(self, message: Message, state: FSMContext, user: int, lang: str, page: str) -> None:
        await state.clear()
        self.db.enroll(user)
        words = WORDS[lang]
        balance, spent, friends = self.db.wallet(user)
        if page == "topup":
            await state.set_data({"category": "credits"})
            if not self.crypto:
                return await message.answer(tr(lang, "support", support=self.cfg.support))
            await state.set_state(Buying.network)
            await message.answer(
                f"✦  <b>AURORA</b>   /   {words['topup']}\n\n"
                f"{words['balance']}   <b>{balance:,} ❄️</b>\n\n{tr(lang,'network')}",
                parse_mode=ParseMode.HTML, reply_markup=menu("net", self.crypto))
        elif page == "stream":
            title, hint = STREAM_COPY[lang]
            await message.answer(
                f"🎬  <b>{title}</b>\n\n💎  {words['balance']}   <b>{balance:,} ❄️</b>\n\n{hint}",
                parse_mode=ParseMode.HTML, reply_markup=stream_controls(lang))
        else:
            link = await self.referral(user)
            await message.answer(f"✦  <b>AURORA</b>   /   {words['balance']}\n\n"
                                 f"<b>{balance:,} ❄️</b>\n{words['spent']} · {spent}\n"
                                 f"👥 {words['friends']} · {friends} (+{min(friends*30,5000)} ❄️)\n\n"
                                 f"{words['invite']} · +30 ❄️\n<code>{escape(link)}</code>",
                                 parse_mode=ParseMode.HTML, disable_web_page_preview=True,
                                 reply_markup=keyboard([
                                     self.copy_link(lang, link),
                                     callback(f"🎁 {EXTRAS[lang]['daily']}  ·  +{DAILY_GIFT} ❄️", "hub", "daily"),
                                     callback("🏆 " + AWARDS[lang]["awards"], "hub", "awards"),
                                     callback("📊 " + EXTRAS[lang]["history"], "hub", "history"),
                                     callback(words["topup"], "hub", "topup"),
                                     callback(words["stream"], "hub", "stream")]))

    async def hub_action(self, query: CallbackQuery, state: FSMContext) -> None:
        user = query.from_user.id
        lang = self.lang(user)
        words = WORDS[lang]
        message = query.message
        self.db.enroll(user)
        action = query.data.split(":", 1)[1]
        data = await state.get_data()
        if await state.get_state() in (Buying.language.state, Buying.welcome.state) and not action.startswith("pick:"):
            return await self.stale(query)
        if action.startswith("pick:"):
            if not data.get("match") or query.data.rsplit(":", 1)[0] != data["match"].rsplit(":", 1)[0]:
                return await self.stale(query)
            await query.answer()
            await message.edit_reply_markup(reply_markup=None)
            if query.data != data["match"]:
                await message.answer(f"❌ {REWARD_TEXT[lang][0]}")
                return await self.challenge(message, state, lang, reward=data["reward"])
            await state.clear()
            if self.db.update("UPDATE members SET activated=1 WHERE user_id=? AND activated=0", (user,)):
                await message.answer(f"✅ {REWARD_TEXT[lang][1]}")
            else:
                await message.answer(f"✅ {query.data.rsplit(':', 1)[1]}")
            return await self.home(message, user, lang)
        if action == "language":
            await query.answer()
            await state.clear()
            await state.set_state(Buying.language)
            return await self.language_menu(message, lang)
        if action == "daily":
            if not self.db.claim_daily(user):
                return await query.answer(EXTRAS[lang]["claimed"], show_alert=True)
            await query.answer(f"🎁 +{DAILY_GIFT} ❄️")
            return await self.history(message, user, lang)
        if action == "categories":
            await query.answer()
            await state.clear()
            return await self.categories(message, state, lang)
        if action in {"awards","achievements","catalog","purchases","special"} or re.fullmatch(
                r"(?:level|claim|photo_list|video_list|purchases|item|owned):[0-9]{1,12}", action):
            await state.clear()
            if action.startswith("claim:"):
                level = int(action.split(":")[1])
                if not 1 <= level <= len(LEVELS):
                    return await self.stale(query)
                claimed = self.db.claim_level(user, level)
                if not claimed:
                    label = "claimed" if self.db.wallet(user)[2] >= LEVELS[level-1][0] else "locked"
                    return await query.answer(AWARDS[lang][label], show_alert=True)
                await query.answer(f"🎁 +{LEVELS[level-1][1]} ❄️")
                action = f"level:{level}"
            else:
                await query.answer()
            return await self.collection(message, user, lang, action, edit=True)
        if action == "history":
            await query.answer()
            return await self.history(message, user, lang)
        if action == "orders":
            await query.answer()
            return await self.show_orders(message, user)
        if action in {"topup", "balance", "stream"}:
            await query.answer()
            return await self.section(message, state, user, lang, action)
        if action in {"photo", "video"}:
            await query.answer()
            extensions = {".jpg", ".jpeg", ".png"} if action == "photo" else {".mp4"}
            group = self.libraries[action]
            if group:
                files = dict(self.db.conn.execute(
                    "SELECT uid,file_id FROM library WHERE chat=? AND kind=? ORDER BY rowid", (group, action)))
            else:
                files = {path.name: FSInputFile(path) for path in sorted(Path("media").glob("*"), key=lambda p: (p.stat().st_mtime_ns, p.name))
                         if path.is_file() and path.suffix.lower() in extensions}
            if not files:
                return await message.answer(words["empty"])
            # Start ordered playback independently of the previous random selection.
            cursor = f"ordered:{action}"
            last = self.db.conn.execute("SELECT uid FROM last_media WHERE user=? AND kind=?",
                                        (user, cursor)).fetchone()
            keys = list(files)
            uid = keys[(keys.index(last[0]) + 1) % len(keys)] if last and last[0] in files else keys[0]
            if not self.db.spend(user, 1):
                return await self.shortfall(message, user, lang, 1)
            send = message.answer_photo if action == "photo" else message.answer_video
            try:
                await send(files[uid], has_spoiler=True, protect_content=True,
                           reply_markup=stream_controls(lang), **photo_caption(action, lang))
                self.db.update("INSERT OR REPLACE INTO last_media VALUES (?,?,?)", (user,cursor,uid))
            except (TelegramAPIError, OSError):
                self.db.update("UPDATE members SET spent=spent-1 WHERE user_id=?", (user,))
                await message.answer(tr(lang, "unavailable"))
            return
        if action == "home":
            await query.answer()
            await state.clear()
            return await self.home(message, user, lang)
        return await self.stale(query)

    async def collection(self, message: Message, user: int, lang: str, action: str,
                         edit: bool = False) -> None:
        labels = AWARDS[lang] | WORDS[lang]
        balance, _, friends, bought = self.db.account(user)
        unlocked = friends >= 1000 or bought >= 10000
        page, _, value = action.partition(":")
        number = int(value or 0)
        rows = []

        def button(text: str, target: str) -> InlineKeyboardButton:
            return callback(text, "hub", target)

        def progress(count: int, goal: int) -> str:
            filled = min(10, count * 10 // goal)
            return f"{'▰'*filled}{'▱'*(10-filled)}  {count:,} / {goal:,}"

        if page == "awards":
            body = f"🏅 <b>{labels['awards']}</b>\n\n{labels['balance']}   {balance:,} ❄️"
            rows = [
                [button(f"🎁 {EXTRAS[lang]['daily']}  +{DAILY_GIFT} ❄️", "daily")],
                [button("🏆 " + labels["levels"], "level:1")],
                [button("🎯 " + labels["achievements"], "achievements")],
            ]
        elif page == "level" and 1 <= number <= len(LEVELS):
            goal, reward = LEVELS[number-1]
            taken = self.db.conn.execute("SELECT 1 FROM activity WHERE user_id=? AND kind=?",
                                         (user, action)).fetchone()
            status = "claimed" if taken else "claim" if friends >= goal else "locked"
            body = (f"🏆 <b>{labels['levels']}</b>\n\n{labels['level']} {number} / {len(LEVELS)}\n"
                    f"👥 {labels['friends']}\n{progress(friends,goal)}\n\n🎁 <b>+{reward:,} ❄️</b>\n"
                    f"{labels['remaining']}   {max(0,goal-friends):,} 👥")
            controls = [button(labels[status], f"claim:{number}")]
            if number > 1:
                controls.insert(0, button("◀", f"level:{number-1}"))
            if number < len(LEVELS):
                controls.append(button("▶", f"level:{number+1}"))
            rows = [controls, [self.share(lang, await self.referral(user))],
                    [button("‹ " + labels["awards"], "awards")]]
        elif page in {"achievements","special"}:
            if page == "special" and unlocked:
                clip = Path("media/special/twilight.mp4")
                if not clip.is_file():
                    return await message.answer(labels["empty"])
                return await message.answer_video(FSInputFile(clip), protect_content=True,
                                                  has_spoiler=True, caption="✦ AURORA · Twilight")
            link = await self.referral(user)
            body = (f"🎯 <b>{labels['achievements']}</b>\n\n{labels['either']}\n\n"
                    f"👥 {labels['friends']}\n{progress(friends,1000)}\n"
                    f"{labels['remaining']}   {max(0,1000-friends):,}\n\n"
                    f"💎 {labels['topup']}\n{progress(bought,10000)}\n"
                    f"{labels['remaining']}   {max(0,10000-bought):,} ❄️\n\n"
                    f"{labels['invite']}\n<code>{escape(link)}</code>")
            if unlocked:
                rows.append([button("🔓 " + labels["special"], "special")])
            else:
                body += f"\n\n🔒 {labels['special']} · {labels['locked']}"
            rows.extend([[self.copy_link(lang,link)], [self.share(lang,link)],
                         [button(labels["topup"],"topup"),button(labels["awards"],"awards")]])
        elif page == "catalog":
            body = f"🗂 <b>{labels['catalog']}</b>\n\n{labels['balance']}   {balance:,} ❄️"
            for kind, icon in (("photo","📷"),("video","🎬")):
                rows.append([button(f"{icon} {labels[kind]}",f"{kind}_list:0")])
            rows.extend([[button(("🔓 " if unlocked else "🔒 ") + labels["special"], "special")],
                         [button(tr(lang,"category"), "categories")],
                         [button("🛍 " + labels["purchases"], "purchases")]])
        elif page in {"item","owned"}:
            return await self.catalog_media(message,user,lang,number,page=="owned")
        elif page in {"purchases","photo_list","video_list"}:
            offset = number * 8
            owned = page == "purchases"
            if owned:
                items = self.db.conn.execute(
                    "SELECT rowid,kind,1 AS paid FROM media_orders WHERE user=? ORDER BY rowid DESC LIMIT 9 OFFSET ?",
                    (user,offset)).fetchall()
                title = labels["purchases"]
            else:
                kind = page.split("_")[0]
                items = self.db.conn.execute("""SELECT l.rowid,l.kind,m.uid IS NOT NULL AS paid FROM library l
                    LEFT JOIN media_orders m ON m.uid=l.uid AND m.user=?
                    WHERE l.chat=? AND l.kind=? ORDER BY l.rowid LIMIT 9 OFFSET ?""",
                    (user,self.libraries[kind],kind,offset)).fetchall()
                title = labels[kind]
            body = f"✦ <b>{title}</b>\n\n{labels['balance']}   {balance:,} ❄️"
            if not items:
                body += "\n" + EXTRAS[lang]["empty"]
            for i,item in enumerate(items[:8],offset+1):
                price = "✓" if item["paid"] else f"{labels['buy']} · 1 ❄️"
                target = "owned" if owned else "item"
                rows.append([button(f"{labels[item['kind']]} {i}   ·   {price}",f"{target}:{item['rowid']}")])
            arrows = []
            if number:
                arrows.append(button("◀",f"{page}:{number-1}"))
            if len(items)>8:
                arrows.append(button("▶",f"{page}:{number+1}"))
            if arrows:
                rows.append(arrows)
            if owned:
                rows.append([button(ORDER_LABEL[lang],"orders")])
            rows.append([button("‹ " + labels["catalog"],"catalog")])
        else:
            return await message.answer(tr(lang,"unavailable"))
        send = message.edit_text if edit else message.answer
        await send(body,parse_mode=ParseMode.HTML,reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

    async def catalog_media(self, message: Message, user: int, lang: str, item: int, owned: bool) -> None:
        conn = self.db.conn
        if owned:
            row = conn.execute("SELECT * FROM media_orders WHERE rowid=? AND user=?", (item,user)).fetchone()
        else:
            row = conn.execute("SELECT * FROM library WHERE rowid=?", (item,)).fetchone()
            if row and self.libraries.get(row["kind"]) != row["chat"]:
                row = None
        if not row:
            return await message.answer(tr(lang,"unavailable"))
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            purchased = conn.execute("SELECT 1 FROM media_orders WHERE user=? AND uid=?",
                                     (user,row["uid"])).fetchone()
            insufficient = not purchased and self.db.wallet(user)[0] < 1
            if not purchased and not insufficient:
                conn.execute("INSERT INTO media_orders VALUES (?,?,?,?)",
                             (user,row["uid"],row["kind"],row["file_id"]))
                conn.execute("UPDATE members SET spent=spent+1 WHERE user_id=?", (user,))
        if insufficient:
            return await self.shortfall(message,user,lang,1)
        send = message.answer_photo if row["kind"]=="photo" else message.answer_video
        try:
            await send(row["file_id"], protect_content=True, has_spoiler=True,
                       **photo_caption(row["kind"], lang))
        except TelegramAPIError:
            if not purchased:
                with conn:
                    if conn.execute("DELETE FROM media_orders WHERE user=? AND uid=?",
                                    (user,row["uid"])).rowcount:
                        conn.execute("UPDATE members SET spent=spent-1 WHERE user_id=?", (user,))
            await message.answer(tr(lang,"unavailable"))

    async def history(self, message: Message, user: int, lang: str) -> None:
        labels = WORDS[lang] | EXTRAS[lang]
        for level in range(1, len(LEVELS)+1):
            labels[f"level:{level}"] = f"{AWARDS[lang]['level']} {level}"
        rows = self.db.recent_activity(user)
        entries = [f"<code>{row['stamp']}  {row['points']:+,}</code>  {labels[row['kind']]}"
                   for row in rows]
        body = "\n".join(entries) or labels["empty"]
        balance = self.db.wallet(user)[0]
        await message.answer(
            f"✦  <b>{labels['history']}</b>   ·   UTC\n\n{body}\n\n"
            f"{labels['balance']}   <b>{balance:,} ❄️</b>",
            parse_mode=ParseMode.HTML, reply_markup=menu("hub", {
                "balance": labels["balance"], "home": PAY_TEXT[lang][2]}))

    async def shortfall(self, message: Message, user: int, lang: str, cost: int) -> None:
        words = WORDS[lang]
        balance = self.db.wallet(user)[0]
        await message.answer(f"{words['balance']} · {balance} ❄️\n{words['missing']} · {cost-balance} ❄️",
                             reply_markup=menu("hub", {"topup": words["topup"], "balance": words["invite"]}))

    async def categories(self, message: Message, state: FSMContext, lang: str) -> None:
        await state.set_state(Buying.category)
        labels = {key: CATEGORY_LABEL[lang].format(n=number)
                  for number, key in enumerate(CATEGORIES, start=1)}
        await message.answer(tr(lang, "category"), reply_markup=menu("cat", labels))

    async def choose_category(self, query: CallbackQuery, state: FSMContext) -> None:
        key = query.data.split(":", 1)[1]
        if key not in CATEGORIES:
            await self.stale(query)
            return
        lang = self.lang(query.from_user.id)
        await state.set_data({"category": key})
        if not self.crypto:
            return await self.stale(query)
        await state.set_state(Buying.network)
        await query.answer()
        await query.message.edit_text(f"{category_name(lang,key)}\n{tr(lang, 'network')}",
                                      reply_markup=menu("net", self.crypto))

    async def choose_network(self, query: CallbackQuery, state: FSMContext) -> None:
        method = query.data.split(":", 1)[1]
        if method in self.crypto:
            await self.prompt(query, state, method)
        else:
            await self.stale(query)

    def amount_prompt(self, lang: str, category: str, method: str) -> str:
        minimum = 5 if category == "credits" else CATEGORIES[category]["minimum"]
        return tr(lang, "amount", low=minimum, high=1000)

    async def prompt(self, query: CallbackQuery, state: FSMContext, method: str) -> None:
        lang = self.lang(query.from_user.id)
        data = await state.update_data(method=method)
        await state.set_state(Buying.amount)
        await query.answer()
        prompt = self.amount_prompt(lang, data["category"], method)
        if data["category"] == "credits":
            rate = f"{self.crypto[method]}  ·  $1 → {POINTS_PER_USD} ❄️"
            prompt = f"{rate}\n\n{prompt}"
        await query.message.edit_text(prompt, reply_markup=menu("hub", {"home": "⌂ " + PAY_TEXT[lang][2]}))

    async def amount(self, message: Message, state: FSMContext) -> None:
        await self.issue(message, state, message.from_user.id, (message.text or "").strip())

    async def issue(self, message: Message, state: FSMContext, user: int, value: str) -> None:
        lang = self.lang(user)
        data = await state.get_data()
        key, method = data["category"], data["method"]
        minimum = 5 if key == "credits" else CATEGORIES[key]["minimum"]
        maximum = 1000
        if (not re.fullmatch(r"[0-9]{1,4}", value)
                or not minimum <= int(value) <= maximum):
            await message.answer(self.amount_prompt(lang, key, method))
            return
        usd = Decimal(value)
        paid = self.db.conn.execute(
            "SELECT count(*) FROM invoices WHERE user_id=? AND status='paid'", (user,)
        ).fetchone()[0]
        vip = key != "credits" and paid >= 3 and self.cfg.vip_discount > 0
        if vip:
            usd = max(Decimal("0.01"), (usd * (1 - self.cfg.vip_discount)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP))
        name = category_name(lang, key)
        credits = None
        if key == "credits":
            credits = int(value) * POINTS_PER_USD
            delivery = f"{name} +{credits:,}"
            name = delivery
        else:
            payloads = CATEGORIES[key]["delivery"]
            delivery = payloads[lang] if payloads else tr(lang, "sample", name=name)
        try:
            row = await self.payments.create(user, method, usd, key, delivery, points=credits)
            if vip:
                discount = format((self.cfg.vip_discount * 100).normalize(), "f")
                await message.answer(tr(lang, "vip", discount=discount, usd=usd))
            await self.crypto_invoice(message, lang, name, row)
        except (AmountUnavailable, TelegramAPIError, httpx.HTTPError, ValueError, ArithmeticError, KeyError, sqlite3.Error) as exc:
            LOG.warning("Invoice creation or display failed (%s)", type(exc).__name__)
            await message.answer(tr(lang, "unavailable"))
        finally:
            await state.clear()

    async def crypto_invoice(self, message: Message, lang: str, name: str, row: sqlite3.Row) -> None:
        method = row["method"]
        precision = {"btc": 8, "xmr": 12}.get(method, 6)
        amount = format(Decimal(row["amount"]).scaleb(-precision), f".{precision}f")
        coin = {"btc": "BTC", "xmr": "XMR"}.get(method, "USDT")
        address = escape(self.cfg.addresses[method])
        confirmations = (tr(lang, "confirmations", count=CONFIRMATIONS[method])
                         if method in CONFIRMATIONS else tr(lang, "finalized"))
        body = "\n".join([
            f"✦  <b>AURORA</b>   /   {escape(self.crypto[method])}", "",
            f"<b>{tr(lang, 'invoice')}</b>",
            tr(lang, "pay", amount=amount, usd=row["quoted_usd"], coin=coin),
            tr(lang, "receive", name=escape(name)), "",
            tr(lang, "amount_copy"), f"<code>{amount}</code>",
            tr(lang, "address_copy"), f"<code>{address}</code>", "",
            tr(lang, "valid"), tr(lang, "exact"), tr(lang, "fee"),
            confirmations,
        ])
        buttons = self.invoice_actions(lang, row["id"])
        await message.answer(body, parse_mode=ParseMode.HTML, reply_markup=keyboard(buttons))

    def invoice_actions(self, lang: str, invoice_id: str) -> list[InlineKeyboardButton]:
        return [
            callback(tr(lang, "check"), "check", invoice_id),
            InlineKeyboardButton(text=tr(lang, "contact"), url=f"https://t.me/{self.cfg.support}"),
        ]

    @staticmethod
    def valid_stars(row: sqlite3.Row | None, user: int, currency: str, total: int) -> bool:
        return bool(row and row["method"] == "stars" and row["user_id"] == user
                    and currency == "XTR" and row["amount"] == total)

    async def checkout(self, query: PreCheckoutQuery) -> None:
        await query.answer(ok=False, error_message=tr(self.lang(query.from_user.id), "unavailable"))

    async def success(self, message: Message) -> None:
        payment = message.successful_payment
        row = self.db.get(payment.invoice_payload)
        user = message.from_user.id
        if (not self.valid_stars(row, user, payment.currency, payment.total_amount)
                or not row["checkout"]):
            LOG.error("Unexpected Stars receipt in Telegram update for user %s", user)
            return
        if self.db.claim(row, payment.telegram_payment_charge_id, True):
            await self.deliver(row["id"])
        elif row["ref"] != payment.telegram_payment_charge_id:
            LOG.error("Uncredited Stars charge for invoice %s", row["id"])

    async def refund_receipt(self, message: Message) -> None:
        payment = message.refunded_payment
        async with self.delivery_lock:
            self.db.update("UPDATE invoices SET status='refunded' WHERE id=? AND method='stars' "
                           "AND status='paid' AND ref=?", (payment.invoice_payload,
                                                            payment.telegram_payment_charge_id))

    async def deliver(self, invoice_id: str) -> None:
        async with self.delivery_lock:
            row = self.db.get(invoice_id)
            if not row or row["status"] != "paid":
                return
            user = row["user_id"]
            lang = self.lang(user)
            if not row["buyer_sent"]:
                try:
                    await self.bot.send_message(user, tr(lang, "paid", id=row["id"]) + "\n\n" + row["delivery"])
                    self.db.update("UPDATE invoices SET buyer_sent=1 WHERE id=?", (invoice_id,))
                except TelegramAPIError as exc:
                    LOG.warning("Buyer delivery failed for %s (%s)", invoice_id, type(exc).__name__)
            if not row["admin_sent"]:
                method = NETWORKS.get(row["method"], "Telegram Stars")
                try:
                    await self.bot.send_message(
                        self.cfg.admin, f"Paid order {invoice_id}\nCategory: {category_name('en', row['category'])}"
                        f"\nMethod: {method}\nUser ID: {user}"
                    )
                    self.db.update("UPDATE invoices SET admin_sent=1 WHERE id=?", (invoice_id,))
                except TelegramAPIError as exc:
                    LOG.warning("Admin notification failed for %s (%s)", invoice_id, type(exc).__name__)

    async def check_payment(self, invoice_id: str, *, report_failure: bool = False) -> sqlite3.Row:
        async with self.check_locks[hash(invoice_id) % len(self.check_locks)]:
            try:
                await asyncio.wait_for(self.payments.check(invoice_id), timeout=25)
            except Exception as exc:
                LOG.warning("Payment check failed for %s (%s)", invoice_id, type(exc).__name__)
                if report_failure:
                    raise
            return self.db.get(invoice_id)

    async def scan_btc(self, message: Message, row: sqlite3.Row, lang: str) -> None:
        invoice = row["id"]
        amount = Decimal(row["amount"]).scaleb(-8)
        words = WORDS[lang]
        home = menu("hub", {"home": "⌂ " + PAY_TEXT[lang][2]})
        try:
            status = await message.answer(f"⏳ {words['checking']}\n{amount:.8f} BTC")
            for attempt in range(1, 13):
                try:
                    row = await self.check_payment(invoice, report_failure=True)
                except Exception:
                    await status.edit_text(PAY_TEXT[lang][3], reply_markup=home)
                    return
                if row["status"] == "paid":
                    await self.deliver(invoice)
                    await status.edit_text(tr(lang, "paid", id=invoice), reply_markup=home)
                    return
                if row["status"] == "expired":
                    await status.edit_text(tr(lang, "expired"), reply_markup=home)
                    return
                if row["ref"] or attempt == 12:
                    detail = f"⛓ {row['ref']}" if row["ref"] else f"{amount:.8f} BTC · 12/12"
                    await status.edit_text(f"{tr(lang,'pending')}\n{detail}", reply_markup=home)
                    return
                await status.edit_text(f"⏳ {words['checking']}  {attempt}/12\n{amount:.8f} BTC")
                await asyncio.sleep(5)
        except Exception as exc:
            LOG.warning("BTC status update failed for %s (%s)", invoice, type(exc).__name__)
        finally:
            self.scans.pop(invoice, None)

    async def check_button(self, query: CallbackQuery) -> None:
        row = self.owned_row(query)
        if not row:
            await self.stale(query)
            return
        # Acknowledge immediately so slow public RPC calls cannot time out the callback.
        lang = self.lang(query.from_user.id)
        await query.answer(WORDS[lang]["checking"])
        if row["method"] == "btc" and row["status"] == "pending":
            if row["id"] not in self.scans:
                self.scans[row["id"]] = asyncio.create_task(self.scan_btc(query.message, row, lang))
            return
        if row["method"] != "stars":
            row = await self.check_payment(row["id"])
        if row["status"] == "paid":
            await self.deliver(row["id"])
        if row["status"] != "paid" or row["buyer_sent"]:
            status = {"paid": "paid", "pending": "pending", "expired": "expired"}.get(
                row["status"], "unavailable"
            )
            await query.message.answer(tr(lang, status, id=row["id"]))

    def owned_row(self, query: CallbackQuery) -> sqlite3.Row | None:
        row = self.db.get(query.data.split(":", 1)[1])
        return row if row and row["user_id"] == query.from_user.id else None

    async def orders(self, message: Message) -> None:
        await self.show_orders(message, message.from_user.id)

    async def show_orders(self, message: Message, user: int) -> None:
        lang = self.lang(user)
        rows = self.db.conn.execute(
            """SELECT id,category,created FROM invoices JOIN orders ON id=invoice_id WHERE user_id=?
               AND status='paid' UNION ALL SELECT id,category,created FROM redemptions WHERE user_id=?
               ORDER BY created DESC LIMIT 10""", (user,user)
        ).fetchall()
        if not rows:
            await message.answer(tr(lang, "empty"))
            return
        await message.answer(ORDER_LABEL[lang], reply_markup=menu("order", {
            row["id"]: f"{category_name(lang, row['category'])} · {row['id'][-6:]}" for row in rows
        }))

    async def replay(self, query: CallbackQuery) -> None:
        row = self.owned_row(query)
        if not row:
            row = self.db.conn.execute("SELECT delivery,'paid' AS status FROM redemptions WHERE id=? AND user_id=?",
                                       (query.data.split(":",1)[1],query.from_user.id)).fetchone()
        if not row or row["status"] != "paid":
            await self.stale(query)
            return
        await query.answer()
        await query.message.answer(row["delivery"])

    async def stale(self, query: CallbackQuery) -> None:
        await query.answer(tr(self.lang(query.from_user.id), "unavailable"), show_alert=True)

    async def info(self, message: Message, command: CommandObject) -> None:
        key = "terms" if command.command.lower() == "terms" else "support"
        await message.answer(tr(self.lang(message.from_user.id), key, support=self.cfg.support))

    async def stats(self, message: Message) -> None:
        if message.from_user.id != self.cfg.admin:
            return
        users = self.db.conn.execute("SELECT count(*) FROM users").fetchone()[0]
        rows = self.db.conn.execute(
            """SELECT category, count(*) AS sales FROM invoices JOIN orders ON id=invoice_id
               WHERE status='paid' GROUP BY category"""
        ).fetchall()
        await message.answer("\n".join([f"Users: {users}", "Paid orders by category"] + [
            f"{category_name('en', row['category'])}: {row['sales']}" for row in rows
        ]))

    async def broadcast(self, message: Message, command: CommandObject) -> None:
        if message.from_user.id != self.cfg.admin:
            return
        body = (command.args or "").strip()
        if not 1 <= len(body) <= 4096:
            await message.answer("Usage: /broadcast <text>")
            return
        targets = self.db.conn.execute("SELECT id FROM users").fetchall()
        sent = 0
        for target in targets:
            try:
                try:
                    await self.bot.send_message(target["id"], body)
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(exc.retry_after)
                    await self.bot.send_message(target["id"], body)
                sent += 1
            except TelegramAPIError:
                pass
            await asyncio.sleep(0.06)
        await message.answer(f"Sent to {sent} of {len(targets)} users.")

    async def refund(self, message: Message, command: CommandObject) -> None:
        if message.from_user.id != self.cfg.admin:
            return
        invoice_id = (command.args or "").strip()
        if not re.fullmatch(r"[0-9a-f]{24}", invoice_id):
            await message.answer("Usage: /refund <invoice_id>")
            return
        async with self.delivery_lock:
            row = self.db.get(invoice_id)
            if not row or row["method"] != "stars" or row["status"] != "paid":
                await message.answer("This invoice has no refundable Stars charge.")
                return
            try:
                refunded = await self.bot.refund_star_payment(
                    user_id=row["user_id"], telegram_payment_charge_id=row["ref"]
                )
            except TelegramAPIError as exc:
                LOG.warning("Stars refund failed for %s (%s)", invoice_id, type(exc).__name__)
                await message.answer("Telegram did not confirm the refund. Check the Stars history.")
                return
            if refunded:
                self.db.update("UPDATE invoices SET status='refunded' WHERE id=? AND status='paid'",
                               (invoice_id,))
                await message.answer(f"Refunded {invoice_id}.")

    async def watch(self) -> None:
        while True:
            started = time.monotonic()
            try:
                await self.watch_once()
            except Exception as exc:
                LOG.error("Watcher cycle failed (%s)", type(exc).__name__)
            await asyncio.sleep(max(1, 30 - (time.monotonic() - started)))

    async def watch_once(self) -> None:
        unsent = self.db.conn.execute(
            "SELECT id FROM invoices WHERE status='paid' AND (buyer_sent=0 OR admin_sent=0)"
        ).fetchall()
        for row in unsent:
            await self.deliver(row["id"])
            await asyncio.sleep(0.06)
        self.db.update("UPDATE invoices SET status='expired' WHERE status='pending' "
                       "AND method='stars' AND checkout IS NULL AND created<=?",
                       (int(time.time()) - 2 * HOUR,))
        if self.cfg.enable_crypto:
            pending = self.db.conn.execute(
                "SELECT id FROM invoices WHERE status='pending' AND method!='stars' ORDER BY created"
            ).fetchall()
            for row in pending:
                checked = await self.check_payment(row["id"])
                if checked["status"] == "paid":
                    await self.deliver(checked["id"])
                await asyncio.sleep(0.25)


async def main() -> None:
    cfg = load_config()
    db = DB(cfg.db_path)
    dispatcher = Dispatcher(fsm_strategy=FSMStrategy.GLOBAL_USER, events_isolation=SimpleEventIsolation())
    async with Bot(cfg.token) as bot, httpx.AsyncClient(timeout=8, follow_redirects=False) as client:
        shop = Shop(cfg, db, Payments(cfg, db, client), bot)
        await shop.resolve_sources(bot)
        dispatcher.include_router(shop.uploads)
        dispatcher.include_router(shop.router)
        watcher = asyncio.create_task(shop.watch())
        try:
            await dispatcher.start_polling(bot, close_bot_session=False)
        finally:
            watcher.cancel()
            scans = list(shop.scans.values())
            for task in scans:
                task.cancel()
            await asyncio.gather(*scans, return_exceptions=True)
            with suppress(asyncio.CancelledError):
                await watcher
            db.conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    for logger in ("aiogram", "httpx", "httpcore", "aiohttp"):
        logging.getLogger(logger).setLevel(logging.CRITICAL)
    try:
        asyncio.run(main())
    except (ValueError, ArithmeticError, sqlite3.Error) as exc:
        token = os.getenv("BOT_TOKEN", "").strip()
        detail = str(exc).replace(token, "[redacted]") if token else str(exc)
        LOG.error("Cannot start shop (%s): %s", type(exc).__name__, detail)
        raise SystemExit(1) from None
    except Exception as exc:
        LOG.error("Shop exited (%s)", type(exc).__name__)
        raise SystemExit(1) from None
