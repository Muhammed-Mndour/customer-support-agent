"""Questions for the policy search, each with the section that answers it.

Written the way customers talk, avoiding the words of the document where possible:
a question that copies the document would be found by any search. Every section has
at least one question. A question has two right sections only when each of them
answers it alone.
"""

QUESTIONS = [
    # Returns and refunds
    ("I got my blender three weeks ago, is it too late to send it back?", ["Return window"]),
    ("قدامي كام يوم أرجّع المنتج؟", ["Return window"]),
    ("I threw the box away, will you still take it back?", ["Condition of the item"]),
    ("Can I get more money than what I spent, for the trouble you caused me?", ["Refund amount"]),
    ("Why is my 1800 EGP refund still under review?", ["Supervisor approval"]),
    ("It's been four days and I still don't see the money in my bank account", ["When the money arrives"]),
    ("Do I have to bring the product to you myself?", ["Collecting the item"]),
    ("I changed my mind, but the package is already on its way", ["Cancelling an order"]),
    ("I called off my order, do I get my money back by itself?", ["Refund for a cancelled or delayed order"]),
    ("Can I swap my shoes for a bigger size?", ["Exchanges"]),
    # Shipping and delivery
    ("I live in Aswan, when will my stuff get here?", ["Delivery times"]),
    ("How much do I need to spend so that shipping is free?", ["Delivery fees"]),
    ("Can you send it with a different courier? I don't like Aramex", ["Delivery companies"]),
    ("Why did the arrival date of my order move?", ["Delayed orders"]),
    ("I was at work when the driver knocked, will someone come again?", ["If you miss the courier"]),
    ("I moved to a new apartment, can you bring it there instead?", ["Changing the address"]),
    # Warranty
    ("My earbuds died after a year and a half, am I still covered?", ["Warranty periods"]),
    ("Is there any guarantee on a bag?", ["Warranty periods"]),
    ("The air fryer just stopped heating one day, will you fix it for nothing?",
     ["What the warranty covers", "Making a warranty claim"]),
    ("I dropped my smart watch in the pool", ["What the warranty does not cover"]),
    ("A guy in my street tried to fix it and now it's worse", ["What the warranty does not cover"]),
    ("How long does a repair take?", ["Making a warranty claim"]),
    ("It broke in the first week, should I get it repaired or get my money back?", ["Warranty or refund"]),
    ("The lamp gave me an electric shock", ["Safety problems"]),
    # Payment
    ("Do you accept American Express?", ["Payment methods"]),
    ("Can I give the driver 7000 pounds in notes when he arrives?", ["Cash on delivery"]),
    ("Money left my account but nothing has shipped yet, is that normal?", ["When your card is charged"]),
    ("The checkout gave an error but my balance went down", ["Failed payments"]),
    ("My company needs an official bill for its accountants", ["Invoices"]),
    ("Is there an extra charge if I don't pay online?", ["Cash on delivery"]),
]
