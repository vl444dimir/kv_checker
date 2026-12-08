from functools import lru_cache
from hashlib import sha256
import winreg
from xml.etree import ElementTree as ET

from sources import identity


APP_ID = "KvChecker.Domik"


@lru_cache(maxsize=1)
def notifier():
    from winrt.windows.ui.notifications import ToastNotificationManager

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Software\\Classes\\AppUserModelId\\" + APP_ID) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "Домик")
    return ToastNotificationManager.create_toast_notifier(APP_ID)


def notify_flat(flat):
    from winrt.windows.data.xml.dom import XmlDocument
    from winrt.windows.ui.notifications import ToastNotification

    key = identity(flat.url)
    if not key:
        return
    sender = notifier()
    toast = ET.Element("toast", activationType="protocol", launch=flat.url)
    content = ET.SubElement(ET.SubElement(toast, "visual"), "binding", template="ToastGeneric")
    details = [f"{flat.price:,} ₸".replace(",", " ")]
    if flat.area:
        details.append(f"{flat.area:g} м²")
    if flat.floor:
        details.append(f"{flat.floor}/{flat.floors} этаж" if flat.floors else f"{flat.floor} этаж")
    for line in ("Найдена квартира · " + flat.source, " · ".join(details), flat.address or flat.city):
        ET.SubElement(content, "text").text = "".join(c for c in line if c.isprintable())[:250]
    document = XmlDocument()
    document.load_xml(ET.tostring(toast, encoding="unicode"))
    message = ToastNotification(document)
    message.tag = sha256(key.encode()).hexdigest()[:16]
    message.group = "flats"
    sender.show(message)
