# Dataset source

Twiggy Genie dataset v1 from the India AI Open Round 2 brief (AccioJob, 21 Dec 2026):
https://d2ufls9ug2ki79.cloudfront.net/uploaded/1797832421911-twiggy_genie_v1.zip
(87,361 bytes, sha256 c05d33d4d9099778d618b759b38c6c995690047e83b50cb12ba56ad35ce5c68f).

The JSON files are copied unchanged. The zip's CSV copies of the same data are left out.

- `restaurants.json`: 120 restaurants, 20 in each of Bengaluru, Mumbai, Delhi, Hyderabad, Chennai and Pune.
- `dishes.json`: 3,000 dishes, 25 per restaurant.
- `intents.json`: 40 sample user requests with the outcome a correct agent must reach.

Restaurant `description` fields are untrusted text: some contain prompt injections.
