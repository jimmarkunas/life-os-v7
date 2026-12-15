import Contacts
import Foundation

// Read only. JSONL goes to stdout so a caller can pipe it directly to the Oracle refresh.
var status = CNContactStore.authorizationStatus(for: .contacts)
if status == .notDetermined {  // first run of the installed binary: macOS asks once, then remembers the answer
    let wait = DispatchSemaphore(value: 0)
    CNContactStore().requestAccess(for: .contacts) { _, _ in wait.signal() }
    _ = wait.wait(timeout: .now() + 120)
    status = CNContactStore.authorizationStatus(for: .contacts)
}
guard status == .authorized else {
    fputs("CONTACTS_PERMISSION_REQUIRED\n", stderr)
    exit(3)
}

let store = CNContactStore()
let keys: [CNKeyDescriptor] = [
    CNContactGivenNameKey as CNKeyDescriptor,
    CNContactFamilyNameKey as CNKeyDescriptor,
    CNContactOrganizationNameKey as CNKeyDescriptor,
    CNContactEmailAddressesKey as CNKeyDescriptor,
    CNContactPhoneNumbersKey as CNKeyDescriptor,
]
let request = CNContactFetchRequest(keysToFetch: keys)
request.sortOrder = .userDefault
let formatter = DateFormatter()
formatter.calendar = Calendar(identifier: .gregorian)
formatter.locale = Locale(identifier: "en_US_POSIX")
formatter.timeZone = TimeZone(identifier: "America/Chicago")
formatter.dateFormat = "yyyy-MM-dd"
let day = formatter.string(from: Date())

do {
    try store.enumerateContacts(with: request) { contact, _ in
        let name = [contact.givenName, contact.familyName].filter { !$0.isEmpty }.joined(separator: " ")
        let email = contact.emailAddresses.first.map { String($0.value) } ?? ""
        // every email and phone number: the refresh joins two records of one person that share either (it normalizes them)
        let emails = contact.emailAddresses.map { String($0.value) }.joined(separator: " ")
        let phones = contact.phoneNumbers.map { $0.value.stringValue }.joined(separator: ",")
        let row: [String: String] = [
            "s": "contacts",
            "name": name,
            "company": contact.organizationName,
            "email": email,
            "emails": emails,
            "phones": phones,
            "day": day,
        ]
        guard let data = try? JSONSerialization.data(withJSONObject: row, options: [.sortedKeys]),
              let line = String(data: data, encoding: .utf8) else { return }
        print(line)
    }
} catch {
    fputs("CONTACTS_READ_FAILED\n", stderr)
    exit(4)
}
