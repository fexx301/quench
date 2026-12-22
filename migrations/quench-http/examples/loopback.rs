//! An HTTP client and server on loopback, using every part of the library. The client sends a chunked
//! request a few bytes at a time, so the server sees partial input at every stage.
use quench_http::{parse_headers, ChunkedDecoder, Error, Header, Request, Response};
use std::io::{Error as IoError, ErrorKind, Read, Result, Write};
use std::net::{TcpListener, TcpStream};

const LIMIT: usize = 64 * 1024;

fn bad(what: &str) -> IoError {
    IoError::new(ErrorKind::InvalidData, what.to_string())
}

/// Appends whatever arrives next and returns the previous length.
fn receive(stream: &mut TcpStream, buf: &mut Vec<u8>) -> Result<usize> {
    let mut block = [0; 1024];
    let (last, n) = (buf.len(), stream.read(&mut block)?);
    if n == 0 || last + n > LIMIT {
        return Err(bad("connection closed early or message too large"));
    }
    buf.extend_from_slice(&block[..n]);
    Ok(last)
}

fn serve(mut stream: TcpStream) -> Result<()> {
    let (mut buf, mut last) = (Vec::new(), 0);
    let head = loop {
        let mut slots = [Header::EMPTY; 32];
        let mut request = Request::new(&mut slots);
        match request.parse(&buf, last) {
            Ok(n) => {
                let chunked = request.headers().iter().any(|h| {
                    h.name.is_some_and(|n| n.eq_ignore_ascii_case(b"transfer-encoding")) && h.value == b"chunked"
                });
                if !chunked {
                    return Err(bad("this example only accepts chunked bodies"));
                }
                println!("server parsed {} {} after {n} bytes", text(request.method), text(request.path));
                break n;
            }
            Err(Error::Partial) => last = receive(&mut stream, &mut buf)?,
            Err(Error::Invalid) => return Err(bad("invalid request")),
        }
    };
    let mut body = buf.split_off(head);
    let (mut decoder, mut ready) = (ChunkedDecoder::new(false), 0);
    let extra = loop {
        let (n, result) = decoder.decode(&mut body[ready..]);
        ready += n;
        match result {
            Ok(extra) => break extra,
            Err(Error::Partial) => {
                body.truncate(ready);
                receive(&mut stream, &mut body)?;
            }
            Err(Error::Invalid) => return Err(bad("invalid chunk")),
        }
    };
    let mut trailers = body.split_off(ready);
    trailers.truncate(extra);
    loop {
        let (mut slots, mut count) = ([Header::EMPTY; 8], 0);
        match parse_headers(&trailers, &mut slots, &mut count, 0) {
            Ok(_) => {
                for h in &slots[..count] {
                    println!("server read trailer {}: {}", text(h.name), text(Some(h.value)));
                }
                break;
            }
            Err(Error::Partial) => receive(&mut stream, &mut trailers)?,
            Err(Error::Invalid) => return Err(bad("invalid trailer")),
        };
    }
    write!(stream, "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n", body.len())?;
    stream.write_all(&body)
}

fn text(bytes: Option<&[u8]>) -> std::borrow::Cow<'_, str> {
    String::from_utf8_lossy(bytes.unwrap_or_default())
}

fn main() -> Result<()> {
    let listener = TcpListener::bind("127.0.0.1:0")?;
    let mut client = TcpStream::connect(listener.local_addr()?)?;
    let server = std::thread::spawn(move || serve(listener.accept()?.0));
    let wire = b"POST /echo HTTP/1.1\r\nHost: localhost\r\nTransfer-Encoding: chunked\r\n\r\n\
                 6\r\nhello \r\n5;note=x\r\nworld\r\n0\r\nChecksum: none\r\n\r\n";
    for piece in wire.chunks(7) {
        client.write_all(piece)?;
    }
    let mut reply = Vec::new();
    client.read_to_end(&mut reply)?;
    server.join().expect("server panicked")?;
    let mut slots = [Header::EMPTY; 8];
    let mut response = Response::new(&mut slots);
    let head = response.parse(&reply, 0).map_err(|_| bad("invalid response"))?;
    println!("client got {} {} · {}", response.status.unwrap_or(0), text(response.reason), text(Some(&reply[head..])));
    assert_eq!(&reply[head..], b"hello world");
    Ok(())
}
