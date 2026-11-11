"""Small self-contained documents for category and live provider checks."""
import pymupdf as fitz

DOCUMENTS = {
    'academic': ('Statistics coursework', [
        'Shared: Use Python or R. Submit one ZIP. Each numbered exercise is required.',
        'Data A: 2, 4, 6, 8. Data B: 1, 3, 5, 7.',
        '1. Compute the mean and median of Data A. Show the calculation steps.',
        '2. Compute the mean and median of Data B. Show the calculation steps.',
        '3. Compare the results of exercises 1 and 2 in a short paragraph.',
    ]),
    'research': ('Study of two library sessions', [
        'Shared: Use only the observations below. Keep all results anonymous.',
        'Morning session: 10, 12, 14 visitors. Evening session: 6, 9, 12 visitors.',
        '1. Analyze the morning session: calculate its average and range.',
        '2. Analyze the evening session: calculate its average and range.',
        '3. Compare both analyses and state one limitation of this small sample.',
        'No new data collection or experiment is requested.',
    ]),
    'shared_project': ('Community room inventory', [
        'Shared: Work from the counts below. Put the completed lists in one folder.',
        'Shelf A: 3 pens, 5 pencils. Shelf B: 4 pens, 2 pencils.',
        '1. Create an inventory list for shelf A with item names and quantities.',
        '2. Create an inventory list for shelf B with item names and quantities.',
        '3. Combine both lists into a total inventory with a count for each item.',
        'No purchases or additional activities are requested.',
    ]),
}


def category_pdf(category):
    title, paragraphs = DOCUMENTS[category]
    with fitz.open() as doc:
        page = doc.new_page()
        page.insert_text((45, 60), title, fontsize=19)
        for index, text in enumerate(paragraphs):
            assert page.insert_textbox(fitz.Rect(45, 105+index*70, 550, 165+index*70), text, fontsize=11) >= 0
        return doc.tobytes()
