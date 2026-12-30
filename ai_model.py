"""Expiry status and donation recommendation.

The original version trained a scikit-learn decision tree on a tiny
hand-written table. That table reduces to three rules, so the same
results are produced here in plain Python with no heavy dependencies:

    days_left < 0        -> Expired
    0 <= days_left <= 7  -> Near Expiry
    days_left > 7        -> Fresh
"""


def predict_status(days_left):
    if days_left < 0:
        return "Expired"
    if days_left <= 7:
        return "Near Expiry"
    return "Fresh"


def donation_recommendation(days_left, quantity):
    if days_left < 0:
        return "Do Not Donate - Expired"
    if quantity <= 0:
        return "Not Required"
    if days_left <= 3:
        return "Donate Soon - Check Food Safety"
    if days_left <= 7:
        return "Consider Donation - Check Food Safety"
    return "Not Required"
