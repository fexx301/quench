//! The safe API. Upstream's own suite runs through the C ABI, see scripts/http_migration.py.
use quench_http::{parse_headers, ChunkedDecoder, Error, Header, Request, Response};

#[test]
fn request_errors_keep_the_parsed_prefix() {
    let mut slots = [Header::EMPTY; 1];
    let mut r = Request::new(&mut slots);
    assert_eq!(r.parse(b"GET /a HTTP/1.1\r\nA: 1\r\nB: 2\r\n\r\n", 0), Err(Error::Invalid));
    assert_eq!((r.method, r.path, r.minor_version), (Some(&b"GET"[..]), Some(&b"/a"[..]), Some(1)));
    assert_eq!(r.headers(), [Header { name: Some(b"A"), value: b"1" }]);
    assert_eq!(r.parse(b"GET /b", 0), Err(Error::Partial));
    assert_eq!((r.path, r.headers().len()), (None, 0));
}

#[test]
fn response_and_continuation_lines() {
    let mut slots = [Header::EMPTY; 2];
    let mut r = Response::new(&mut slots);
    let wire = b"HTTP/1.0 404  Not Found\nA: b \t\n c\n\nbody";
    assert_eq!(r.parse(wire, 0), Ok(wire.len() - 4));
    assert_eq!((r.status, r.reason), (Some(404), Some(&b"Not Found"[..])));
    assert_eq!(r.headers(), [Header { name: Some(b"A"), value: b"b" }, Header { name: None, value: b" c" }]);
}

#[test]
fn last_len_beyond_the_input_is_partial() {
    // C reads out of bounds here.
    assert_eq!(parse_headers::<Header>(b"\r\n\r\n", &mut [], &mut 0, usize::MAX), Err(Error::Partial));
}

#[test]
fn chunks_decode_at_every_split() {
    let wire = b"1a\r\nabcdefghijklmnopqrstuvwxyz\r\n3;x=y\r\n123\r\n0\r\nT: 1\r\n\r\nNEXT";
    for split in 0..=wire.len() - 4 {
        let (mut d, mut body, mut ready) = (ChunkedDecoder::new(true), Vec::new(), 0);
        for part in [&wire[..split], &wire[split..]] {
            body.truncate(ready);
            body.extend_from_slice(part);
            let (n, result) = d.decode(&mut body[ready..]);
            ready += n;
            if let Ok(extra) = result {
                assert_eq!(&body[ready..ready + extra], if split == wire.len() - 4 { &b""[..] } else { b"NEXT" });
                break;
            }
            assert_eq!(result, Err(Error::Partial));
        }
        assert_eq!(&body[..ready], b"abcdefghijklmnopqrstuvwxyz123", "split {split}");
    }
}
