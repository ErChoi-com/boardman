//
// One block of AES, for every block of Nordic's chips that encrypts.
//
using System;
using System.Security.Cryptography;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public static class NrfAes
    {
        public static byte[] Block(byte[] key, byte[] data)
        {
            using(var aes = Aes.Create())
            {
                aes.Key = key;
                return aes.EncryptEcb(data, PaddingMode.None);
            }
        }
    }
}
