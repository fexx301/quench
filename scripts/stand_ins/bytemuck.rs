//! Stand-in: what qoi uses of bytemuck.
#![no_std]
pub unsafe trait Pod: Copy + 'static {}
unsafe impl Pod for u8 {}
unsafe impl Pod for u16 {}
unsafe impl Pod for u32 {}
unsafe impl<T: Pod, const N: usize> Pod for [T; N] {}

pub fn cast<A: Pod, B: Pod>(a: A) -> B {
    assert!(size_of::<A>() == size_of::<B>());
    unsafe { core::mem::transmute_copy(&a) }
}

pub fn cast_slice<A: Pod, B: Pod>(a: &[A]) -> &[B] {
    let n = size_of_val(a);
    assert!(n % size_of::<B>() == 0 && align_of::<B>() == 1);
    unsafe { core::slice::from_raw_parts(a.as_ptr() as *const B, n / size_of::<B>()) }
}

pub fn cast_slice_mut<A: Pod, B: Pod>(a: &mut [A]) -> &mut [B] {
    let n = size_of_val(a);
    assert!(n % size_of::<B>() == 0 && align_of::<B>() == 1);
    unsafe { core::slice::from_raw_parts_mut(a.as_mut_ptr() as *mut B, n / size_of::<B>()) }
}
