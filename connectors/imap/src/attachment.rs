use mailparse::{MailHeaderMap, ParsedMail};
use tracing::debug;

/// A raw attachment extracted from an email MIME tree, ready for server-side
/// content extraction via the connector manager.
#[derive(Debug, Clone)]
pub struct RawAttachment {
    pub filename: String,
    pub mime_type: String,
    pub data: Vec<u8>,
}

/// MIME types of attachments sent to the connector manager for text
/// extraction (lowercase, as compared).
const SUPPORTED_MIME_TYPES: &[&str] = &[
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    "application/vnd.ms-word.document.macroenabled.12",
    "application/vnd.ms-word.template.macroenabled.12",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.template",
    "application/vnd.ms-excel.sheet.macroenabled.12",
    "application/vnd.ms-excel.template.macroenabled.12",
    "application/vnd.ms-excel.sheet.binary.macroenabled.12",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow",
    "application/vnd.openxmlformats-officedocument.presentationml.template",
    "application/vnd.ms-powerpoint.presentation.macroenabled.12",
    "application/vnd.ms-powerpoint.slideshow.macroenabled.12",
    "application/vnd.ms-powerpoint.template.macroenabled.12",
    "application/vnd.oasis.opendocument.text",
    "application/vnd.oasis.opendocument.text-template",
    "application/vnd.oasis.opendocument.text-master",
    "application/vnd.oasis.opendocument.text-flat-xml",
    "application/vnd.oasis.opendocument.spreadsheet",
    "application/vnd.oasis.opendocument.spreadsheet-template",
    "application/vnd.oasis.opendocument.spreadsheet-flat-xml",
    "application/vnd.oasis.opendocument.presentation",
    "application/vnd.oasis.opendocument.presentation-template",
    "application/vnd.oasis.opendocument.presentation-flat-xml",
    "application/vnd.oasis.opendocument.graphics",
    "application/vnd.oasis.opendocument.graphics-template",
    "application/vnd.oasis.opendocument.graphics-flat-xml",
    "application/vnd.sun.xml.writer",
    "application/vnd.sun.xml.calc",
    "application/vnd.sun.xml.impress",
    "application/vnd.sun.xml.draw",
    "application/rtf",
    "text/rtf",
    "message/rfc822",
    "application/vnd.ms-outlook",
    "text/plain",
    "text/html",
    "text/csv",
    "text/markdown",
    "image/jpeg",
    "image/png",
    "image/tiff",
    "image/gif",
    "image/bmp",
    "image/webp",
];

/// Extensions of attachments sent for extraction whatever their declared
/// type: mail clients often label files `application/octet-stream` or with
/// some other generic type.
const SUPPORTED_EXTENSIONS: &[&str] = &[
    "pdf", "doc", "dot", "docx", "docm", "dotx", "dotm", "xls", "xlt", "xlsx", "xlsm", "xlsb",
    "xltx", "xltm", "ppt", "pps", "pot", "pptx", "pptm", "ppsx", "ppsm", "potx", "potm", "odt",
    "ott", "odm", "ods", "ots", "odp", "otp", "odg", "otg", "fodt", "fods", "fodp", "fodg", "sxw",
    "stw", "sxg", "sxc", "stc", "sxi", "sti", "sxd", "std", "rtf", "eml", "msg", "txt", "html",
    "htm", "csv", "md", "markdown", "jpg", "jpeg", "png", "tif", "tiff", "gif", "bmp", "webp",
];

/// Parts that stand in for an attachment removed from the message:
/// Thunderbird swaps a deleted attachment for a `text/x-moz-deleted` note
/// named "Deleted: <file name>", and other clients point to removed or
/// detached files with `message/external-body`. Neither holds the file, so
/// sending one for extraction under the file's extension fails.
const REMOVED_ATTACHMENT_MIME_TYPES: &[&str] = &["text/x-moz-deleted", "message/external-body"];

/// Check whether a MIME type is one we can extract text from.
fn is_supported(mime: &str) -> bool {
    SUPPORTED_MIME_TYPES.contains(&mime)
}

fn has_supported_extension(filename: &str) -> bool {
    filename
        .rsplit_once('.')
        .is_some_and(|(_, ext)| SUPPORTED_EXTENSIONS.contains(&ext.to_ascii_lowercase().as_str()))
}

/// The MIME type an attachment is sent with: its declared type when that is
/// supported, else `application/octet-stream`, which the connector manager
/// resolves by the file extension. `None` when neither is supported.
fn extraction_mime_type(declared: &str, filename: &str) -> Option<String> {
    if is_supported(declared) {
        Some(declared.to_string())
    } else if has_supported_extension(filename) {
        Some("application/octet-stream".to_string())
    } else {
        None
    }
}

/// Recursively walk the MIME tree and collect raw bytes from all supported attachments.
pub fn collect_raw_attachments(mail: &ParsedMail) -> Vec<RawAttachment> {
    let mut out = Vec::new();
    collect_attachments(mail, &mut out);
    out
}

fn collect_attachments(mail: &ParsedMail, out: &mut Vec<RawAttachment>) {
    let declared_ct = normalize_mime(&mail.ctype.mimetype.to_ascii_lowercase());
    if REMOVED_ATTACHMENT_MIME_TYPES.contains(&declared_ct.as_str()) {
        debug!(
            "Skipping removed attachment {:?} ({})",
            attachment_filename(mail),
            declared_ct
        );
        return;
    }

    // Resolve a filename from Content-Disposition or Content-Type parameters.
    // Per RFC 2183, a part may have `Content-Disposition: attachment` without
    // a filename parameter — in that case we generate a synthetic name from
    // the MIME type so the part is not silently dropped.
    let filename = attachment_filename(mail).or_else(|| {
        let disposition = mail.get_content_disposition();
        if disposition.disposition == mailparse::DispositionType::Attachment {
            Some(synthetic_filename(&declared_ct))
        } else {
            None
        }
    });

    if let Some(name) = filename {
        let effective_ct = extraction_mime_type(&declared_ct, &name)
            .filter(|_| !is_embedded_image(mail, &declared_ct, &name));
        if let Some(effective_ct) = effective_ct {
            match mail.get_body_raw() {
                Ok(data) if !data.is_empty() => {
                    debug!("Collected {} bytes from attachment '{}'", data.len(), name);
                    out.push(RawAttachment {
                        filename: name,
                        mime_type: effective_ct,
                        data,
                    });
                }
                Ok(_) => {
                    debug!("Attachment '{}' has empty body, skipping", name);
                }
                Err(e) => {
                    debug!("Failed to get body of attachment '{}': {}", name, e);
                }
            }
        }
    }

    for sub in &mail.subparts {
        collect_attachments(sub, out);
    }
}

fn normalize_mime(mime: &str) -> String {
    match mime {
        "image/jpg" | "image/pjpeg" => "image/jpeg",
        "application/x-rtf" => "application/rtf",
        "application/x-pdf" => "application/pdf",
        other => other,
    }
    .to_string()
}

const IMAGE_EXTENSIONS: &[&str] = &["jpg", "jpeg", "png", "tif", "tiff", "gif", "bmp", "webp"];

/// Images referenced from the HTML body by Content-ID (logos, signatures)
/// are part of the message layout, not documents worth OCR.
fn is_embedded_image(mail: &ParsedMail, declared: &str, filename: &str) -> bool {
    let is_image = declared.starts_with("image/")
        || filename
            .rsplit_once('.')
            .is_some_and(|(_, ext)| IMAGE_EXTENSIONS.contains(&ext.to_ascii_lowercase().as_str()));
    is_image
        && mail.get_content_disposition().disposition != mailparse::DispositionType::Attachment
        && mail.headers.get_first_value("Content-ID").is_some()
}

/// Generate a fallback filename from a MIME type for attachments that lack a
/// `filename` parameter (valid per RFC 2183 §2.2).
fn synthetic_filename(mime: &str) -> String {
    let ext = match mime {
        "application/pdf" => "pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document" => "docx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" => "xlsx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation" => "pptx",
        "application/vnd.ms-excel" => "xls",
        "application/msword" => "doc",
        "application/vnd.ms-powerpoint" => "ppt",
        "application/vnd.oasis.opendocument.text" => "odt",
        "application/vnd.oasis.opendocument.spreadsheet" => "ods",
        "application/vnd.oasis.opendocument.presentation" => "odp",
        "application/rtf" | "text/rtf" => "rtf",
        "text/plain" => "txt",
        "text/html" => "html",
        "text/csv" => "csv",
        "text/markdown" => "md",
        "message/rfc822" => "eml",
        "application/vnd.ms-outlook" => "msg",
        "image/jpeg" => "jpg",
        "image/png" => "png",
        "image/tiff" => "tif",
        "image/gif" => "gif",
        "image/bmp" => "bmp",
        "image/webp" => "webp",
        _ => "bin",
    };
    format!("attachment.{}", ext)
}

/// Resolve the filename from Content-Disposition or Content-Type parameters.
fn attachment_filename(mail: &ParsedMail) -> Option<String> {
    let disposition = mail.get_content_disposition();
    // Prefer Content-Disposition filename.
    if let Some(name) = disposition.params.get("filename") {
        if !name.is_empty() {
            return Some(name.to_string());
        }
    }
    // Fall back to Content-Type name parameter.
    if let Some(name) = mail.ctype.params.get("name") {
        if !name.is_empty() {
            return Some(name.to_string());
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_is_supported_known_types() {
        for mime in [
            "application/pdf",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.ms-word.document.macroenabled.12",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "application/vnd.ms-excel",
            "application/vnd.ms-excel.sheet.binary.macroenabled.12",
            "application/msword",
            "application/vnd.ms-powerpoint",
            "application/vnd.oasis.opendocument.text",
            "application/vnd.oasis.opendocument.graphics",
            "application/vnd.sun.xml.writer",
            "application/rtf",
            "message/rfc822",
            "application/vnd.ms-outlook",
            "text/plain",
            "text/html",
            "text/csv",
            "image/png",
        ] {
            assert!(is_supported(mime), "{mime}");
        }
    }

    #[test]
    fn test_is_supported_unknown_types() {
        assert!(!is_supported("application/octet-stream"));
        assert!(!is_supported("application/zip"));
        assert!(!is_supported("video/mp4"));
    }

    #[test]
    fn test_extraction_mime_type_falls_back_to_the_extension() {
        assert_eq!(
            extraction_mime_type("application/msword", "brief.doc").as_deref(),
            Some("application/msword")
        );
        assert_eq!(
            extraction_mime_type("application/octet-stream", "Vorlage.DOTX").as_deref(),
            Some("application/octet-stream")
        );
        assert_eq!(
            extraction_mime_type("application/x-zip-compressed", "praesentation.pptx").as_deref(),
            Some("application/octet-stream")
        );
        assert_eq!(
            extraction_mime_type("application/octet-stream", "mail.msg").as_deref(),
            Some("application/octet-stream")
        );
        assert_eq!(extraction_mime_type("application/zip", "archiv.zip"), None);
        assert_eq!(
            extraction_mime_type("application/octet-stream", "setup"),
            None
        );
    }

    #[test]
    fn test_collects_office_and_mail_attachments_but_not_embedded_images_or_removed_files() {
        let raw = concat!(
            "From: a@example.com\r\nSubject: Anhang\r\nMIME-Version: 1.0\r\n",
            "Content-Type: multipart/mixed; boundary=\"b\"\r\n\r\n",
            "--b\r\nContent-Type: text/plain\r\n\r\nHallo\r\n",
            "--b\r\nContent-Type: application/octet-stream; name=\"Protokoll.doc\"\r\n",
            "Content-Disposition: attachment; filename=\"Protokoll.doc\"\r\n\r\nDOC\r\n",
            "--b\r\nContent-Type: application/vnd.ms-outlook; name=\"Weiterleitung.msg\"\r\n",
            "Content-Disposition: attachment; filename=\"Weiterleitung.msg\"\r\n\r\nMSG\r\n",
            "--b\r\nContent-Type: image/png; name=\"logo.png\"\r\nContent-ID: <logo>\r\n",
            "Content-Disposition: inline; filename=\"logo.png\"\r\n\r\nPNG\r\n",
            "--b\r\nContent-Type: application/zip; name=\"archiv.zip\"\r\n",
            "Content-Disposition: attachment; filename=\"archiv.zip\"\r\n\r\nZIP\r\n",
            "--b\r\nContent-Type: text/x-moz-deleted; name=\"Deleted: Vertrag.pdf\"\r\n",
            "Content-Disposition: inline; filename=\"Deleted: Vertrag.pdf\"\r\n",
            "X-Mozilla-Altered: AttachmentDeleted\r\n\r\n",
            "You deleted an attachment from this message.\r\n",
            "--b\r\nContent-Type: message/external-body; access-type=x-mutt-deleted\r\n",
            "Content-Disposition: attachment; filename=\"Rechnung.pdf\"\r\n\r\n",
            "Content-Type: application/pdf\r\n\r\n",
            "--b--\r\n"
        );
        let mail = mailparse::parse_mail(raw.as_bytes()).unwrap();
        let attachments: Vec<(String, String)> = collect_raw_attachments(&mail)
            .into_iter()
            .map(|a| (a.filename, a.mime_type))
            .collect();
        assert_eq!(
            attachments,
            vec![
                (
                    "Protokoll.doc".to_string(),
                    "application/octet-stream".to_string()
                ),
                (
                    "Weiterleitung.msg".to_string(),
                    "application/vnd.ms-outlook".to_string()
                ),
            ]
        );
    }
}
