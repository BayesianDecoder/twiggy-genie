"""The sentences about money and orders. Code writes these, so a model can't get them wrong."""

from __future__ import annotations

_TEXT = {
    "found": (
        "Here's {items} from {restaurant}, ₹{total:,} in all.",
        "Yeh raha {items}, {restaurant} se, total ₹{total:,}.",
    ),
    "still": (
        "Your ticket is still open: {items} from {restaurant}, ₹{total:,}.",
        "Aapka ticket abhi bhi khula hai: {items}, {restaurant} se, ₹{total:,}.",
    ),
    "confirm": ("Shall I place it? Say yes to confirm.", "Order kar dein? Confirm karne ke liye 'haan' boliye."),
    "second": (
        "Nothing is ordered yet. {reasons} Say yes again if you still want it.",
        "Abhi order nahi hua. {reasons} Phir bhi chahiye toh ek baar aur 'haan' boliye.",
    ),
    "placed": (
        "Done. {restaurant} has your order for ₹{total:,}: {items}. It should take about {eta} minutes.",
        "Ho gaya! {restaurant} ko order mil gaya: {items}, total ₹{total:,}. Lagbhag {eta} minute lagenge.",
    ),
    "declined": (
        "Okay, nothing is ordered. Your cart is still here. What should I change?",
        "Theek hai, order nahi kiya. Cart waisa hi hai. Kya badalna hai?",
    ),
    "again": ("That preview is out of date, so here is a fresh one.", "Woh preview purana ho gaya tha, yeh raha naya."),
    "allergy": (
        "I've added {names} to your allergies. You can change that on your profile.",
        "Maine {names} aapki allergies mein jod diya hai. Profile mein badal sakte hain.",
    ),
    "offline": (
        "My language model isn't available right now, so I can only follow simple requests, such as "
        '"masala dosa under 300".',
        "Abhi mera language model available nahi hai, isliye simple request hi samajh paunga, jaise "
        '"masala dosa under 300".',
    ),
    "what": (
        "What would you like to eat?",
        "Kya khane ka man hai?",
    ),
    "stuck": (
        "I couldn't finish that. Try naming a dish or a restaurant.",
        "Yeh pura nahi ho paya. Kisi dish ya restaurant ka naam bataiye.",
    ),
    "not_placed": (
        "Nothing is ordered until you say yes to a preview.",
        "Jab tak aap preview ko 'haan' nahi kehte, kuch order nahi hota.",
    ),
}


def say(key: str, hinglish: bool = False, **values) -> str:
    return _TEXT[key][hinglish].format(**values)


def item_list(items: list[dict]) -> str:
    return ", ".join(f"{i['quantity']} × {i['name']}" for i in items)
