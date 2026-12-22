use super::*;

fn decode(s: &str) -> Vec<u8> {
    if s == "-" {
        return vec![];
    }
    assert_eq!(s.len() % 2, 0);
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
        .collect()
}

#[test]
fn replay_original_jobs() {
    replay(include_str!("../tests/cases.tsv"));
}

#[test]
fn replay_v5_batch() {
    replay(include_str!("../tests/v5.tsv"));
}

#[test]
fn replay_v51_batch() {
    replay(include_str!("../tests/v51.tsv"));
}

fn replay(corpus: &str) {
    let mut counts = [0; 3];
    for (index, row) in corpus.lines().enumerate() {
        let mut fields = row.split('\t');
        let name = fields.next().unwrap();
        let data = decode(fields.next().unwrap());
        let mut out = vec![0; fields.next().unwrap().parse().unwrap()];
        let expected = fields.next().unwrap().parse::<i32>().unwrap();
        let bytes = decode(fields.next().unwrap());
        let (slot, run): (usize, fn(&[u8], &mut [u8]) -> i32) = match name {
            "dn_comp" => (0, dn_comp::target),
            "dns_parse" => (1, dns_parse::target),
            "ns_parse" => (2, ns_parse::target),
            _ => panic!("unknown module"),
        };
        let rc = run(&data, &mut out);
        assert_eq!(rc, expected, "{name} case {index}");
        assert_eq!(&out[..rc.max(0) as usize], bytes, "{name} case {index}");
        counts[slot] += 1;
    }
    assert_eq!(counts, [400; 3]);
}

#[test]
fn parse_compressed_answer() {
    let wire = decode("123481800001000100000000076578616d706c6503636f6d0000010001c00c0001000100000e1000045db8d822");
    let msg = parse(&wire).unwrap();
    assert_eq!(
        (msg.id, msg.flags, msg.counts),
        (0x1234, 0x8180, [1, 1, 0, 0])
    );
    let rr = &msg.records[1];
    assert_eq!(rr.name, b"example.com");
    assert_eq!((rr.section, rr.kind, rr.class, rr.ttl), (1, 1, 1, 3600));
    assert_eq!(rr.data, [93, 184, 216, 34]);
    let compact = answers(&wire).unwrap();
    assert_eq!(compact[0].data, rr.data);
    assert_eq!((compact[0].type_low, compact[0].offset), (1, 41));
}

#[test]
fn shared_suffix_and_prefix() {
    let names = compress_names(12, &["a.b", "b"]).unwrap();
    assert_eq!(names, decode("0000000000000000000000000161016200c00e"));
}

#[test]
fn input_limits() {
    assert_eq!(parse(&[0; 11]), Err(Error::InvalidMessage));
    assert_eq!(answers(&[0; LIMIT + 1]), Err(Error::Limit));
    assert_eq!(compress_names(16, &[]), Err(Error::Limit));
    assert_eq!(compress_names(0, &["a"; 9]), Err(Error::Limit));
    assert_eq!(
        compress_names(0, &["ok", "a\0b"]),
        Err(Error::InvalidName(1))
    );
}

#[test]
fn all_sections_and_raw_data() {
    let wire = decode("beef8580000100010001000103777777076578616d706c6503636f6d00001c0001c00c001c000100000078001026062800022000010248189325c81946c01000020001000151800006036e7331c010036e7331c010000100010000012c0004c0000201");
    let msg = parse(&wire).unwrap();
    assert_eq!(msg.counts, [1; 4]);
    assert_eq!(msg.records[2].ttl, 86400);
    assert_eq!(msg.records[2].data, b"\x03ns1\xc0\x10");
    assert_eq!(msg.records[3].name, b"ns1.example.com");
    assert_eq!(msg.records[3].data, [192, 0, 2, 1]);
}
