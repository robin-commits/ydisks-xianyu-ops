# Product Management Guide

[中文](商品管理.zh-CN) | English

## Sync existing products

1. Open Product List in the sidebar; the page title is Product Management.
2. Select the seller in Current Account. The page reads that seller’s listings from the Ydisks database.
3. Click Sync Products in the page header to sync the current account.
4. Check the selected account’s product list and confirm titles, prices, images, and product IDs.

The page also offers an automation-rule filter (to find products with no trade automation at all, or missing one of paid delivery, review gift, review reminder, or order-created price change) and a display mode (card or list; the list mode shows 20 products per page with the rule count for each of the four trade automations and the AI customer-service state).

The button at the bottom of a product card reads “Link Delivery Rule” when the product has no associated rule at all, “View Delivery Rules” when it has rules but no paid-delivery rule, and “N delivery rules” when it has paid-delivery rules. The card also shows “N rules” or “Not configured”.

## Add a product manually

More → Register by Xianyu ID creates a local association for a product that already exists on Xianyu but is not recorded in the system. Select the owning account and enter the Xianyu product ID (both required), optionally fill price, title, and image URL, then save and configure automation.

## Publish one product

1. Click Publish Product and select the publishing account.
2. Enter title, inventory, description (the title is used when blank), price, original price (optional), and postage mode. The optional shipping origin may be omitted for a virtual product.
3. Optionally enter a category keyword and fetch a category. One request returns the recommended category plus the other candidates Xianyu offers; when more than one exists, candidate buttons appear under the selected category so you can switch to another. If blank, Xianyu attempts automatic recognition, then uses Electronic Materials as the fallback.
4. Add specifications when needed. Up to two specification types are supported, with at least two values per type, and at most 1500 combinations in total.
5. Fill price and inventory for each generated combination; upload specification images when needed.
6. Upload product images. Up to nine are supported; the first is the main image. Images can be added, removed, or reordered.
7. Recheck account, category, inventory, and images, then click Publish to Xianyu. After a successful publish, the product’s delivery-rule configuration opens automatically.

Single-specification products use one total inventory value. Multi-specification inventory is the sum of combination inventory. After publishing, associate paid-delivery, review-gift, or review-reminder rules in Automation.

### Postage mode

A single listing offers four modes: **free shipping**, **by distance**, **fixed postage** (enter an amount greater than 0) and **no shipping needed** (typical for virtual goods). Through the API or CLI, `postage_mode` accepts only `free`, `distance`, `fixed`, `none` and the synonyms used by bulk tables; it defaults to free when omitted, and unrecognised values are rejected (previously they were published as free shipping). Product templates and bulk listing support the same modes; see [Bulk Listing](Bulk-Listing) for the table values.

## Edit and delete

- The pencil immediately allows editing fields already available on the listing card. Within five minutes, reopening the same card also displays the recently verified details and previously loaded category choices. Ydisks checks the live listing in the background before enabling Save. Missing fields become editable when they arrive. If a field you edited has changed on Xianyu, choose which value to keep. Save to Xianyu updates the original listing and verifies its title, description and single-variant price. The dropdown reuses the listing details and requests only the category recommendations. Reopening the same card within 30 seconds of verification can display its details and previously loaded categories without another platform call. Editing, selecting a new category, or reaching the end of that interval checks the live details. Matching snapshots can reuse successful recommendations for five minutes. The current category stays selected until you choose another. Price reductions alone use the seller markdown action. When Xianyu explicitly rejects the PC edit route, the same seller account can submit the change through the general seller editor. Once verified, the dialog closes and the list refreshes. Multi-variant prices remain read-only.
- AI Customer Service on a product card sets whether AI replies for that product (Inherit Account, Force Enable, or Force Disable) and stores product-specific reference material for AI.
- Stock on a product card adjusts the quantity on Xianyu (single-variant: one number from 1 to 999999; multi-variant: one number per variant from 0 to 999999, at least one above 0). Opening the dialog sends one read request to Xianyu; saving sends one read and one write request, never retried automatically. If the stock changed on Xianyu in the meantime the dialog asks you to reload instead of overwriting. Some categories cannot be edited from the web edition; the dialog then asks you to change the stock in the Xianyu app. To sell out a product, take it off the shelf instead of setting the stock to 0. If Xianyu asks for security verification or the account session has expired, complete verification in the Xianyu app or sign the account in again before retrying.
- Product Management opens on the first account in the saved account order. The Current Account selector controls both the product list and Sync Products.
- Select the account, open Unlisted, select a listing from the live paginated list, and confirm permanent deletion. Ydisks checks that the listing is unlisted before submitting the deletion and removes the local record and rules after Xianyu confirms.
- Unlist on Xianyu refreshes the product list and retains the listing and its rules. Select a listing under Unlisted to relist it or permanently delete it. After Xianyu acknowledges the relist, the item immediately leaves Unlisted and both lists refresh. The page reads the unlisted catalog again if it still returns the old card.
- Use Link Delivery Rule/View Delivery Rules/N delivery rules to inspect the product rules. For specification products, verify every specification match.

## Copy to another account

Choose Copy to Another Account on a card or list row and preview the destination. The first copy of an active single-variant item creates a listing with one unit by default and attaches the source paid-delivery rule.

The preview checks the current seller listings. An unlisted target can be relisted. If the old ID is absent from both the active and unlisted catalogs, the preview identifies the former ID and prepares a new listing. Publishing checks the former ID again. Repeat copies to an active listing show the existing destination ID, current title and proposed title. Confirm Update to edit the title, description, price, images, category and paid-delivery rule while preserving destination inventory. Copying a listing back to the source account edits the original. If Xianyu rejects web editing for the category, the page reports that the listing and rule were not updated. Extra listings created by older reverse copies are retained. Manual and spreadsheet listings without a recorded source cannot be identified automatically.

If Xianyu explicitly rejects a quantity greater than one for a new listing, select Preview With One Unit before confirming publication.

## Bulk listing

See [Bulk Listing](Bulk-Listing). A bulk task runs preflight validation first; each row is marked publishable or needing correction. After start only publishable rows are published, and rows needing correction are not published, so fix the table and run preflight again. Its automatic-delivery columns reference card-group IDs from Card Inventory.

## Product selection

All resource topics are selected by default. Select a subset or enter one custom query. A blank query automatically discovers terms. Ydisks discovery directions include software, AI assets, ebooks and cross-domain file searches. Topics rotate across runs within the eight-page limit. Listings show the category returned by Goofish. With all topics selected, the eight slots normally cover three previously observed multi-seller queries, three new phrases extracted from listings and two rotating scenarios. Missing evidence is filled with scenario terms. Scheduled and manual runs share the same history. The board shows the seller’s stated file format or cloud delivery evidence. Cloud searches use goofish-cli with the first account in the saved account order. The worker reads one page per keyword and globally orders matching cards from all selected topics by wants after deduplication when wants are prioritized, then checks up to twenty distinct items in sequential batches for downloadable digital products. The default ranking compares wants, then collections, then views in descending order. The board shows the source and collection time and retains the last result after a platform access error. On an access restriction, collection stops immediately. Verified eligible items form a partial board with a verification count. If none qualify, the previous board and its timestamp are retained. Open Scheduled Tasks in the strategy header to manage schedules. Open Share Import beside the ranking to paste an item link or shared text.

The selection page starts with a price range of CNY 0–5. Save a custom default or create multiple weekly schedules, each with its own filters, weekdays and Beijing time. Schedules due in the same minute enter the queue separately. The manual search button shows progress and platform errors.

Selection runs a headed browser on demand and checks listings sequentially. The browser group has a 704 MiB memory limit and requires 768 MiB of available system memory to start. systemd clears its private temporary files on exit.

When sorting by wants, a run can reuse up to four details verified within the past thirty minutes in the same account’s preceding cloud results. Matching listings must have the same card text, price and seller, plus a current wants count. Reused collections and views show their original observation time.

### Recent growth

Product selection tracks changes in wants, collections and views by listing ID over 24 hours, 3 days or 7 days. Expand a row to see the observed interval. The baseline must fall within two hours of the requested interval. Missing metrics and samples older than 18 hours leave the change blank. Watch up to 10 listings for serial checks at 09:00 and 21:00 Beijing time. Pause checks or change the watchlist from Recent growth. Exact observations are retained for 30 days.
